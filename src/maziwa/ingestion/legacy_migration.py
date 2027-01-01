"""
Maziwa Intelligence Engine
Legacy V0 -> V6 Migration

Purpose:
    Migrate tender_candidates into the immutable V6 evidence model.

Safety:
    - Verify original evidence bytes before migration.
    - Preserve legacy values without normalizing historical text.
    - Reconstruct acquisition groups from shared legacy metadata.
    - Preserve review status in legacy_sighting_metadata.
    - Keep the legacy table unchanged.
    - Perform all schema and data changes in one transaction.
    - Reject repeat migrations.
"""

import hashlib
import json
import sqlite3

from datetime import datetime, timezone
from pathlib import Path

from maziwa.ingestion.sqlite_store import (
    STORAGE_SCHEMA_VERSION,
    connect_database,
    create_sighting_tables,
    _verify_storage_schema,
)


LEGACY_COLUMNS = (
    "tender_ref",
    "title",
    "procuring_entity",
    "procurement_method",
    "procurement_category",
    "published_at",
    "close_at",
    "addendum_added",
    "source_file",
    "source_sha256",
    "source_row",
    "source_url",
    "ingested_at_utc",
    "review_status",
)


def _sha256_file(path: Path) -> tuple[str, int]:
    """Calculate a file's SHA-256 and byte size."""

    digest = hashlib.sha256()
    size = 0

    with path.open("rb") as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)

    return digest.hexdigest(), size


def _evidence_path(evidence_root: Path, sha256: str) -> Path:
    """Return the content-addressed evidence path."""

    return (
        evidence_root
        / "sha256"
        / sha256[:2]
        / sha256[2:4]
        / sha256
    )


def _validate_sha256(value) -> str:
    """Validate a legacy SHA-256 fingerprint without changing it."""

    if not isinstance(value, str):
        raise ValueError("Legacy source SHA-256 must be text.")

    if (
        len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ValueError(
            f"Invalid legacy SHA-256 fingerprint: {value!r}"
        )

    return value


def _validate_legacy_rows(rows: list[tuple]) -> None:
    """Reject incomplete or structurally invalid legacy records."""

    if not rows:
        raise ValueError("Legacy database contains no tender records.")

    for index, row in enumerate(rows, start=1):
        record = dict(zip(LEGACY_COLUMNS, row))

        for field in (
            "tender_ref",
            "title",
            "source_file",
            "ingested_at_utc",
            "review_status",
        ):
            value = record[field]

            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"Legacy row {index}: invalid {field}."
                )

        if (
            isinstance(record["source_row"], bool)
            or not isinstance(record["source_row"], int)
            or record["source_row"] < 1
        ):
            raise ValueError(
                f"Legacy row {index}: invalid source_row."
            )

        _validate_sha256(record["source_sha256"])

        # Optional text fields may contain text or NULL.
        # Binary values and other unexpected types are rejected.
        optional_text_fields = (
            "procuring_entity",
            "procurement_method",
            "procurement_category",
            "published_at",
            "close_at",
            "addendum_added",
            "source_url",
        )

        # Inspect each optional field without changing its original value.
        for field in optional_text_fields:

            # Retrieve the original value from the legacy record.
            value = record[field]

            # Accept NULL, but reject anything that is not text.
            if value is not None and not isinstance(value, str):

                # Identify the exact legacy row and problematic field.
                raise ValueError(
                    f"Legacy row {index}: "
                    f"{field} must be text or NULL."
                )


def _acquisition_key(
    source_file: str,
    source_sha256: str,
    ingested_at_utc: str,
    source_url: str | None,
) -> str:
    """
    Build a deterministic key for a reconstructed legacy acquisition.

    The grouping is inferred from shared legacy metadata. The old
    database did not contain an acquisition ID.
    """

    payload = {
        "source_file": source_file,
        "source_sha256": source_sha256,
        "ingested_at_utc": ingested_at_utc,
        "source_url": source_url,
    }

    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")

    return "legacy-v0:" + hashlib.sha256(canonical).hexdigest()


def _legacy_snapshot(connection: sqlite3.Connection) -> list[tuple]:
    """Read all legacy records in deterministic order."""

    return connection.execute(
        """
        SELECT
            tender_ref,
            title,
            procuring_entity,
            procurement_method,
            procurement_category,
            published_at,
            close_at,
            addendum_added,
            source_file,
            source_sha256,
            source_row,
            source_url,
            ingested_at_utc,
            review_status
        FROM tender_candidates
        ORDER BY tender_ref, source_row
        """
    ).fetchall()


def migrate_legacy_database(
    database_path: Path,
    evidence_root: Path,
) -> dict:
    """
    Migrate a V0 tender_candidates database into V6.

    evidence_root must point to the directory containing:
        sha256/<first-2>/<next-2>/<full-sha256>

    Returns a summary dictionary after a successful commit.
    """

    database_path = Path(database_path)
    evidence_root = Path(evidence_root)

    connection = connect_database(database_path)

    try:
        # Acquire the write reservation before checking migration state.
        # This prevents another writer from changing the database between
        # the V0 eligibility check and the migration writes.
        connection.execute("BEGIN IMMEDIATE")

        # -------------------------------------------------
        # 1. VERIFY MIGRATION ELIGIBILITY
        # -------------------------------------------------

        version = connection.execute(
            "PRAGMA user_version"
        ).fetchone()[0]

        if version != 0:
            raise RuntimeError(
                "Migration requires a V0 database. "
                f"Found schema version {version}."
            )

        legacy_exists = connection.execute(
            """
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'tender_candidates'
            """
        ).fetchone()

        if not legacy_exists:
            raise RuntimeError(
                "Legacy table tender_candidates was not found."
            )

        # The write transaction already protects the eligibility check.
        # Snapshot and validate legacy records while holding that reservation.
        original_rows = _legacy_snapshot(connection)
        _validate_legacy_rows(original_rows)

        # -------------------------------------------------
        # 2. VERIFY ALL ORIGINAL EVIDENCE FILES
        # -------------------------------------------------

        evidence_by_hash = {}

        for row in original_rows:
            record = dict(zip(LEGACY_COLUMNS, row))
            sha256 = record["source_sha256"]

            if sha256 in evidence_by_hash:
                continue

            evidence_path = _evidence_path(
                evidence_root,
                sha256,
            )

            if not evidence_path.is_file():
                raise FileNotFoundError(
                    "Original evidence file is missing: "
                    f"{evidence_path}"
                )

            actual_hash, actual_size = _sha256_file(evidence_path)

            if actual_hash != sha256:
                raise ValueError(
                    "Evidence fingerprint mismatch for "
                    f"{record['source_file']}."
                )

            evidence_by_hash[sha256] = {
                "path": evidence_path,
                "size": actual_size,
            }

        # -------------------------------------------------
        # 3. CREATE V6 SCHEMA THROUGH THE MIGRATION GATE
        # -------------------------------------------------

        create_sighting_tables(
            connection,
            _legacy_migration=True,
        )

        migration_time = datetime.now(
            timezone.utc
        ).isoformat()

        # -------------------------------------------------
        # 4. REGISTER UNIQUE SOURCE FILES
        # -------------------------------------------------

        source_ids = {}

        for sha256, evidence in evidence_by_hash.items():
            cursor = connection.execute(
                """
                INSERT INTO source_files (
                    source_sha256,
                    source_size_bytes,
                    stored_at_utc
                )
                VALUES (?, ?, ?)
                """,
                (
                    sha256,
                    evidence["size"],
                    migration_time,
                ),
            )

            source_ids[sha256] = cursor.lastrowid

        # -------------------------------------------------
        # 5. RECONSTRUCT ACQUISITION GROUPS
        # -------------------------------------------------

        acquisition_ids = {}

        for row in original_rows:
            record = dict(zip(LEGACY_COLUMNS, row))

            signature = (
                record["source_file"],
                record["source_sha256"],
                record["ingested_at_utc"],
                record["source_url"],
            )

            if signature in acquisition_ids:
                continue

            acquisition_key = _acquisition_key(*signature)
            source_id = source_ids[record["source_sha256"]]

            cursor = connection.execute(
                """
                INSERT INTO source_acquisitions (
                    acquisition_key,
                    source_id,
                    source_file,
                    source_url,
                    source_retrieved_at_utc,
                    source_terms_url,
                    ingested_at_utc
                )
                VALUES (?, ?, ?, ?, NULL, NULL, ?)
                """,
                (
                    acquisition_key,
                    source_id,
                    record["source_file"],
                    record["source_url"],
                    record["ingested_at_utc"],
                ),
            )

            acquisition_ids[signature] = cursor.lastrowid

        # -------------------------------------------------
        # 6. MIGRATE SIGHTINGS AND LEGACY METADATA
        # -------------------------------------------------

        for row in original_rows:
            record = dict(zip(LEGACY_COLUMNS, row))

            source_id = source_ids[record["source_sha256"]]

            signature = (
                record["source_file"],
                record["source_sha256"],
                record["ingested_at_utc"],
                record["source_url"],
            )

            acquisition_id = acquisition_ids[signature]

            addendum = record["addendum_added"]

            if addendum is not None:
                addendum = str(addendum)

            cursor = connection.execute(
                """
                INSERT INTO tender_sightings (
                    source_id,
                    source_row,
                    tender_ref,
                    title,
                    procuring_entity,
                    procurement_method,
                    procurement_category,
                    published_at,
                    close_at,
                    addendum_added
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    record["source_row"],
                    record["tender_ref"],
                    record["title"],
                    record["procuring_entity"],
                    record["procurement_method"],
                    record["procurement_category"],
                    record["published_at"],
                    record["close_at"],
                    addendum,
                ),
            )

            sighting_id = cursor.lastrowid

            connection.execute(
                """
                INSERT INTO acquisition_sightings (
                    acquisition_id,
                    sighting_id
                )
                VALUES (?, ?)
                """,
                (
                    acquisition_id,
                    sighting_id,
                ),
            )

            connection.execute(
                """
                INSERT INTO legacy_sighting_metadata (
                    sighting_id,
                    legacy_table,
                    legacy_review_status,
                    migrated_at_utc
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    sighting_id,
                    "tender_candidates",
                    record["review_status"],
                    migration_time,
                ),
            )

        # -------------------------------------------------
        # 7. FINGERPRINT ALL RECORDS CREATED BY THIS MIGRATION
        # -------------------------------------------------

        from maziwa.preservation.record_integrity import (
            append_missing_record_fingerprints,
        )
        append_missing_record_fingerprints(
            connection,
            origin="MIGRATED",
        )

        # -------------------------------------------------
        # 8. VERIFY THE MIGRATED DATABASE
        # -------------------------------------------------

        if connection.execute(
            "PRAGMA user_version"
        ).fetchone()[0] != STORAGE_SCHEMA_VERSION:
            raise RuntimeError("Schema version verification failed.")

        _verify_storage_schema(connection)

        expected_sightings = len(original_rows)
        expected_sources = len(evidence_by_hash)
        expected_acquisitions = len(acquisition_ids)

        actual_counts = {
            "source_files": connection.execute(
                "SELECT COUNT(*) FROM source_files"
            ).fetchone()[0],
            "source_acquisitions": connection.execute(
                "SELECT COUNT(*) FROM source_acquisitions"
            ).fetchone()[0],
            "tender_sightings": connection.execute(
                "SELECT COUNT(*) FROM tender_sightings"
            ).fetchone()[0],
            "acquisition_sightings": connection.execute(
                "SELECT COUNT(*) FROM acquisition_sightings"
            ).fetchone()[0],
            "legacy_sighting_metadata": connection.execute(
                "SELECT COUNT(*) FROM legacy_sighting_metadata"
            ).fetchone()[0],
        }

        expected_counts = {
            "source_files": expected_sources,
            "source_acquisitions": expected_acquisitions,
            "tender_sightings": expected_sightings,
            "acquisition_sightings": expected_sightings,
            "legacy_sighting_metadata": expected_sightings,
        }

        if actual_counts != expected_counts:
            raise RuntimeError(
                "Migration count verification failed. "
                f"Expected {expected_counts}; got {actual_counts}."
            )

        if _legacy_snapshot(connection) != original_rows:
            raise RuntimeError(
                "Legacy records changed during migration."
            )

        foreign_key_errors = connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

        if foreign_key_errors:
            raise RuntimeError(
                f"Foreign-key verification failed: {foreign_key_errors}"
            )

        integrity = connection.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0]

        if integrity != "ok":
            raise RuntimeError(
                f"SQLite integrity verification failed: {integrity}"
            )

        # -------------------------------------------------
        # 9. COMMIT ONLY AFTER ALL CHECKS PASS
        # -------------------------------------------------

        connection.commit()

        return {
            "schema_version": STORAGE_SCHEMA_VERSION,
            "legacy_records_preserved": expected_sightings,
            "sources_migrated": expected_sources,
            "acquisitions_reconstructed": expected_acquisitions,
            "sightings_migrated": expected_sightings,
            "links_created": expected_sightings,
            "legacy_metadata_preserved": expected_sightings,
            "foreign_key_check": "passed",
            "integrity_check": integrity,
        }

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()
