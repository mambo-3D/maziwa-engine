
"""
Maziwa Intelligence Engine
SQLite Storage Module

Purpose:
    Store original source files, acquisition history,
    extracted tender observations, and legacy metadata.

Storage architecture:

    1. source_files
       One record per unique file content.

    2. source_acquisitions
       One record per genuine acquisition event.

    3. tender_sightings
       One record per tender appearance in a source file.

    4. acquisition_sightings
       Links acquisitions to the sightings they produced.

    5. legacy_sighting_metadata
       Preserves metadata from the original legacy database.

Important principles:
    - Never silently discard an amended tender.
    - Never overwrite historical observations.
    - Repeated acquisitions must be idempotent.
    - Preserve the original source fingerprint.
    - Enable SQLite foreign-key protection.
    - Roll back incomplete imports.
    - Preserve legacy metadata separately.
"""

import sqlite3

from datetime import date, datetime, timezone
from pathlib import Path


# =========================================================
# 1. DATABASE CONNECTION
# =========================================================

def connect_database(database_path: Path) -> sqlite3.Connection:
    """Open a configured Maziwa database connection."""

    database_path = Path(database_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        database_path,
        timeout=30,
    )

    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA recursive_triggers = ON")

    return connection


# =========================================================
# 2. VALUE CONVERSION
# =========================================================

def convert_value(value):
    """Convert Excel values into SQLite-compatible values."""

    if isinstance(value, datetime):
        return value.isoformat(sep=" ")

    if isinstance(value, date):
        return value.isoformat()

    if isinstance(value, bool):
        return int(value)

    return value


# =========================================================
# 3. LEGACY STORAGE
# =========================================================

def save_candidates(
    records: list[dict],
    database_path: Path,
    source_file: str,
    source_sha256: str,
) -> tuple[int, int]:
    """
    Legacy storage function.

    Retained temporarily for compatibility with the original
    import_tenders.py pipeline.

    Do not use this for the new V3 storage system.
    """

    database_path = Path(database_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)

    connection = connect_database(database_path)

    inserted = 0
    skipped = 0

    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tender_candidates (
                tender_ref TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                procuring_entity TEXT,
                procurement_method TEXT,
                procurement_category TEXT,
                published_at TEXT,
                close_at TEXT,
                addendum_added TEXT,
                source_file TEXT NOT NULL,
                source_sha256 TEXT NOT NULL,
                source_row INTEGER NOT NULL,
                source_url TEXT,
                ingested_at_utc TEXT NOT NULL,
                review_status TEXT NOT NULL
            )
            """
        )

        ingested_at = datetime.now(timezone.utc).isoformat()

        connection.execute("BEGIN IMMEDIATE")

        schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
        if schema_version == STORAGE_SCHEMA_VERSION:
            from maziwa.preservation.record_integrity import verify_record_integrity
            integrity_state = verify_record_integrity(connection)
            if not integrity_state["ok"]:
                raise RuntimeError(
                    "Refusing legacy candidate write because the existing "
                    f"record-integrity ledger is invalid: {integrity_state}"
                )

        for record in records:

            tender_ref = record.get("tender_ref")

            if tender_ref is None or not str(tender_ref).strip():
                raise ValueError(
                    "A tender is missing its reference."
                )

            values = (
                str(tender_ref).strip(),
                convert_value(record.get("title")),
                convert_value(record.get("Pe")),
                convert_value(record.get("Procurement Method")),
                convert_value(record.get("Procurement Category")),
                convert_value(record.get("published_at")),
                convert_value(record.get("close_at")),
                convert_value(record.get("addendum_added")),
                source_file,
                source_sha256,
                record["source_row"],
                None,
                ingested_at,
                "unreviewed",
            )

            cursor = connection.execute(
                """
                INSERT INTO tender_candidates (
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
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tender_ref) DO NOTHING
                """,
                values,
            )

            if cursor.rowcount == 1:
                if schema_version == STORAGE_SCHEMA_VERSION:
                    from maziwa.preservation.record_integrity import append_record_fingerprint
                    append_record_fingerprint(
                        connection,
                        "tender_candidates",
                        values[0],
                    )
                inserted += 1
            else:
                skipped += 1

        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()

    return inserted, skipped


# =========================================================
# 4. DATABASE CONFIGURATION
# =========================================================

STORAGE_SCHEMA_VERSION = 6


def _required_text(value, field_name: str) -> str:
    """Validate mandatory text."""

    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text.")

    cleaned = value.strip()

    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty.")

    return cleaned


def _optional_text(value, field_name: str) -> str | None:
    """Normalize optional text. Empty values become SQL NULL."""

    if value is None:
        return None

    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text.")

    cleaned = value.strip()

    return cleaned or None


def _database_text(value) -> str | None:
    """Convert an extracted value into clean database text."""

    if value is None:
        return None

    converted = convert_value(value)

    if isinstance(converted, str):
        converted = converted.strip()
        return converted or None

    return str(converted)


# =========================================================
# 5. LEGACY METADATA TABLE
# =========================================================

def _create_legacy_metadata_table(
    connection: sqlite3.Connection,
) -> None:
    """Create the fifth table for preserving legacy metadata."""

    connection.execute(
        """
        CREATE TABLE legacy_sighting_metadata (

            sighting_id INTEGER PRIMARY KEY,

            legacy_table TEXT NOT NULL
                CHECK(length(trim(legacy_table)) > 0),

            legacy_review_status TEXT NOT NULL
                CHECK(length(trim(legacy_review_status)) > 0),

            migrated_at_utc TEXT NOT NULL,

            FOREIGN KEY(sighting_id)
                REFERENCES tender_sightings(sighting_id)
                ON DELETE RESTRICT
        )
        """
    )



def _create_deadline_alert_reviews_table(
    connection: sqlite3.Connection,
) -> None:
    """Create the append-only log of human deadline-alert review decisions."""

    connection.execute(
        """
        CREATE TABLE deadline_alert_reviews (
            review_id INTEGER PRIMARY KEY,
            event_key TEXT NOT NULL
                CHECK(
                    length(event_key) = 64
                    AND event_key NOT GLOB '*[^0-9a-f]*'
                ),
            review_status TEXT NOT NULL
                CHECK(review_status IN ('acknowledged', 'dismissed', 'reopened')),
            reviewer TEXT NOT NULL
                CHECK(length(trim(reviewer)) > 0),
            review_note TEXT,
            reviewed_at_utc TEXT NOT NULL
        )
        """
    )

    connection.execute(
        """
        CREATE INDEX deadline_alert_reviews_event_idx
        ON deadline_alert_reviews(event_key, review_id)
        """
    )


def _create_sighting_evidence_links_table(
    connection: sqlite3.Connection,
) -> None:
    """Create links from a tender observation to separately acquired evidence."""

    connection.execute(
        """
        CREATE TABLE sighting_evidence_links (
            evidence_link_id INTEGER PRIMARY KEY,
            acquisition_id INTEGER NOT NULL,
            sighting_id INTEGER NOT NULL,
            evidence_role TEXT NOT NULL
                CHECK(evidence_role IN (
                    'TENDER_NOTICE',
                    'ADDENDUM',
                    'BIDDING_DOCUMENT',
                    'OCR_DERIVATIVE',
                    'OTHER'
                )),
            link_basis TEXT NOT NULL
                CHECK(length(trim(link_basis)) > 0),
            link_note TEXT,
            linked_at_utc TEXT NOT NULL,
            FOREIGN KEY(acquisition_id)
                REFERENCES source_acquisitions(acquisition_id)
                ON DELETE RESTRICT,
            FOREIGN KEY(sighting_id)
                REFERENCES tender_sightings(sighting_id)
                ON DELETE RESTRICT,
            UNIQUE(acquisition_id, sighting_id, evidence_role)
        )
        """
    )


def _storage_trigger_definitions() -> dict[str, str]:
    """
    Return the authoritative SQL definitions for all storage protection triggers.

    These definitions are shared by schema creation and verification.
    """

    definitions = {}

    # -----------------------------------------------------
    # CROSS-SOURCE TENDER EVIDENCE LINK PROTECTION
    # -----------------------------------------------------

    definitions["sighting_evidence_links_no_update"] = """
        CREATE TRIGGER sighting_evidence_links_no_update
        BEFORE UPDATE ON sighting_evidence_links
        BEGIN
            SELECT RAISE(
                ABORT,
                'Tender evidence links are append-only'
            );
        END
    """

    definitions["sighting_evidence_links_no_delete"] = """
        CREATE TRIGGER sighting_evidence_links_no_delete
        BEFORE DELETE ON sighting_evidence_links
        BEGIN
            SELECT RAISE(
                ABORT,
                'Tender evidence links are append-only'
            );
        END
    """

    definitions["sighting_evidence_links_no_replace"] = """
        CREATE TRIGGER sighting_evidence_links_no_replace
        BEFORE INSERT ON sighting_evidence_links
        WHEN
            EXISTS (
                SELECT 1
                FROM sighting_evidence_links
                WHERE evidence_link_id = NEW.evidence_link_id
            )
            OR EXISTS (
                SELECT 1
                FROM sighting_evidence_links
                WHERE acquisition_id = NEW.acquisition_id
                  AND sighting_id = NEW.sighting_id
                  AND evidence_role = NEW.evidence_role
            )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Tender evidence links are append-only'
            );
        END
    """

    # -----------------------------------------------------
    # UPDATE AND DELETE PROTECTION FOR THE FIRST FOUR TABLES
    # -----------------------------------------------------

    protected_tables = (
        "source_files",
        "source_acquisitions",
        "tender_sightings",
        "acquisition_sightings",
    )

    for table_name in protected_tables:

        definitions[f"{table_name}_no_update"] = f"""
            CREATE TRIGGER {table_name}_no_update
            BEFORE UPDATE ON {table_name}
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Historical records cannot be updated'
                );
            END
        """

        definitions[f"{table_name}_no_delete"] = f"""
            CREATE TRIGGER {table_name}_no_delete
            BEFORE DELETE ON {table_name}
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Historical records cannot be deleted'
                );
            END
        """

    # -----------------------------------------------------
    # SOURCE FILE DUPLICATE-REPLACEMENT PROTECTION
    # -----------------------------------------------------

    definitions["source_files_no_replace"] = """
        CREATE TRIGGER source_files_no_replace
        BEFORE INSERT ON source_files
        WHEN
            EXISTS (
                SELECT 1
                FROM source_files
                WHERE source_id = NEW.source_id
            )
            OR EXISTS (
                SELECT 1
                FROM source_files
                WHERE source_sha256 = NEW.source_sha256
            )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Source files are append-only'
            );
        END
    """

    # -----------------------------------------------------
    # ACQUISITION DUPLICATE-REPLACEMENT PROTECTION
    # -----------------------------------------------------

    definitions["source_acquisitions_no_replace"] = """
        CREATE TRIGGER source_acquisitions_no_replace
        BEFORE INSERT ON source_acquisitions
        WHEN
            EXISTS (
                SELECT 1
                FROM source_acquisitions
                WHERE acquisition_id = NEW.acquisition_id
            )
            OR EXISTS (
                SELECT 1
                FROM source_acquisitions
                WHERE acquisition_key = NEW.acquisition_key
            )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Source acquisitions are append-only'
            );
        END
    """

    # -----------------------------------------------------
    # SIGHTING DUPLICATE-REPLACEMENT PROTECTION
    # -----------------------------------------------------

    definitions["tender_sightings_no_replace"] = """
        CREATE TRIGGER tender_sightings_no_replace
        BEFORE INSERT ON tender_sightings
        WHEN
            EXISTS (
                SELECT 1
                FROM tender_sightings
                WHERE sighting_id = NEW.sighting_id
            )
            OR EXISTS (
                SELECT 1
                FROM tender_sightings
                WHERE source_id = NEW.source_id
                  AND source_row = NEW.source_row
            )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Tender sightings are append-only'
            );
        END
    """

    # -----------------------------------------------------
    # ACQUISITION-LINK DUPLICATE-REPLACEMENT PROTECTION
    # -----------------------------------------------------

    definitions["acquisition_sightings_no_replace"] = """
        CREATE TRIGGER acquisition_sightings_no_replace
        BEFORE INSERT ON acquisition_sightings
        WHEN EXISTS (
            SELECT 1
            FROM acquisition_sightings
            WHERE acquisition_id = NEW.acquisition_id
              AND sighting_id = NEW.sighting_id
        )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Acquisition relationships are append-only'
            );
        END
    """

    # -----------------------------------------------------
    # ACQUISITION AND SIGHTING SOURCE-MATCH PROTECTION
    # -----------------------------------------------------

    definitions["acquisition_sightings_source_match"] = """
        CREATE TRIGGER acquisition_sightings_source_match
        BEFORE INSERT ON acquisition_sightings
        WHEN NOT EXISTS (
            SELECT 1
            FROM source_acquisitions AS acquisition
            JOIN tender_sightings AS sighting
              ON acquisition.source_id = sighting.source_id
            WHERE acquisition.acquisition_id = NEW.acquisition_id
              AND sighting.sighting_id = NEW.sighting_id
        )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Acquisition and sighting must reference the same source'
            );
        END
    """

    # -----------------------------------------------------
    # LEGACY METADATA UPDATE AND DELETE PROTECTION
    # -----------------------------------------------------

    for action in ("UPDATE", "DELETE"):

        trigger_name = (
            f"legacy_sighting_metadata_no_{action.lower()}"
        )

        definitions[trigger_name] = f"""
            CREATE TRIGGER {trigger_name}
            BEFORE {action} ON legacy_sighting_metadata
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Legacy metadata is append-only'
                );
            END
        """

    # -----------------------------------------------------
    # LEGACY METADATA DUPLICATE-REPLACEMENT PROTECTION
    # -----------------------------------------------------

    definitions["legacy_sighting_metadata_no_replace"] = """
        CREATE TRIGGER legacy_sighting_metadata_no_replace
        BEFORE INSERT ON legacy_sighting_metadata
        WHEN EXISTS (
            SELECT 1
            FROM legacy_sighting_metadata
            WHERE sighting_id = NEW.sighting_id
        )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Legacy metadata is append-only'
            );
        END
    """

    # -----------------------------------------------------
    # APPEND-ONLY DEADLINE ALERT REVIEW HISTORY
    # -----------------------------------------------------

    definitions["deadline_alert_reviews_no_update"] = """
        CREATE TRIGGER deadline_alert_reviews_no_update
        BEFORE UPDATE ON deadline_alert_reviews
        BEGIN
            SELECT RAISE(
                ABORT,
                'Deadline alert reviews are append-only'
            );
        END
    """

    definitions["deadline_alert_reviews_no_delete"] = """
        CREATE TRIGGER deadline_alert_reviews_no_delete
        BEFORE DELETE ON deadline_alert_reviews
        BEGIN
            SELECT RAISE(
                ABORT,
                'Deadline alert reviews are append-only'
            );
        END
    """

    definitions["deadline_alert_reviews_no_replace"] = """
        CREATE TRIGGER deadline_alert_reviews_no_replace
        BEFORE INSERT ON deadline_alert_reviews
        WHEN EXISTS (
            SELECT 1
            FROM deadline_alert_reviews
            WHERE review_id = NEW.review_id
        )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Deadline alert reviews are append-only'
            );
        END
    """

    # V6 adds an append-only ledger for hashes of durable database records.
    from maziwa.preservation.record_integrity import (
        record_integrity_trigger_definitions,
    )
    definitions.update(record_integrity_trigger_definitions())

    return definitions


def _create_storage_triggers(
    connection: sqlite3.Connection,
) -> None:
    """Create all V6 protection triggers from the shared definitions."""

    for trigger_sql in _storage_trigger_definitions().values():
        connection.execute(trigger_sql)


def _normalize_trigger_sql(sql: str) -> str:
    """Normalize whitespace for reliable SQL-definition comparison."""

    return " ".join(sql.strip().rstrip(";").split())


# =========================================================
# 6. DATABASE SCHEMA VERIFICATION
# =========================================================

def _verify_storage_schema(connection: sqlite3.Connection) -> None:
    """Verify all required V6 tables, columns and triggers."""

    required_columns = {
        "source_files": {
            "source_id",
            "source_sha256",
            "source_size_bytes",
            "stored_at_utc",
        },

        "source_acquisitions": {
            "acquisition_id",
            "acquisition_key",
            "source_id",
            "source_file",
            "source_url",
            "source_retrieved_at_utc",
            "source_published_at_utc",
            "source_terms_url",
            "ingested_at_utc",
        },

        "tender_sightings": {
            "sighting_id",
            "source_id",
            "source_row",
            "tender_ref",
            "title",
            "procuring_entity",
            "procurement_method",
            "procurement_category",
            "published_at",
            "close_at",
            "addendum_added",
        },

        "acquisition_sightings": {
            "acquisition_id",
            "sighting_id",
        },

        "legacy_sighting_metadata": {
            "sighting_id",
            "legacy_table",
            "legacy_review_status",
            "migrated_at_utc",
        },

        "deadline_alert_reviews": {
            "review_id",
            "event_key",
            "review_status",
            "reviewer",
            "review_note",
            "reviewed_at_utc",
        },

        "sighting_evidence_links": {
            "evidence_link_id",
            "acquisition_id",
            "sighting_id",
            "evidence_role",
            "link_basis",
            "link_note",
            "linked_at_utc",
        },

        "record_integrity": {
            "integrity_id",
            "record_type",
            "record_key",
            "record_sha256",
            "previous_entry_sha256",
            "entry_sha256",
            "integrity_origin",
            "recorded_at_utc",
        },
    }

    actual_tables = {
        row[0]
        for row in connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            """
        ).fetchall()
    }

    for table_name, expected_columns in required_columns.items():

        if table_name not in actual_tables:
            raise RuntimeError(
                f"Storage schema is missing table: {table_name}"
            )

        actual_columns = {
            row[1]
            for row in connection.execute(
                f"PRAGMA table_info({table_name})"
            ).fetchall()
        }

        missing = expected_columns - actual_columns

        if missing:
            raise RuntimeError(
                f"{table_name} is missing columns: "
                f"{sorted(missing)}"
            )

    # -----------------------------------------------------
    # VERIFY ACTUAL TRIGGER DEFINITIONS
    # -----------------------------------------------------

    # Retrieve the authoritative expected trigger SQL.
    expected_trigger_sql = _storage_trigger_definitions()

    # Read both trigger names and their stored SQL definitions.
    actual_trigger_sql = {
        row[0]: row[1]
        for row in connection.execute(
            """
            SELECT name, sql
            FROM sqlite_master
            WHERE type = 'trigger'
            """
        ).fetchall()
    }

    # Every required trigger must exist.
    missing_triggers = (
        set(expected_trigger_sql) - set(actual_trigger_sql)
    )

    if missing_triggers:
        raise RuntimeError(
            "Storage schema is missing triggers: "
            f"{sorted(missing_triggers)}"
        )

    # Unexpected triggers are also rejected.
    unexpected_triggers = (
        set(actual_trigger_sql) - set(expected_trigger_sql)
    )

    if unexpected_triggers:
        raise RuntimeError(
            "Storage schema contains unexpected triggers: "
            f"{sorted(unexpected_triggers)}"
        )

    # Each existing trigger must have the exact expected definition.
    for trigger_name, expected_sql in expected_trigger_sql.items():

        actual_sql = actual_trigger_sql[trigger_name]

        if (
            actual_sql is None
            or _normalize_trigger_sql(actual_sql)
            != _normalize_trigger_sql(expected_sql)
        ):
            raise RuntimeError(
                f"Invalid trigger definition: {trigger_name}"
            )



# =========================================================
# 7. CREATE OR UPGRADE V6 STORAGE SCHEMA
# =========================================================

def create_sighting_tables(
    connection: sqlite3.Connection,
    *,
    _legacy_migration: bool = False,
) -> None:
    """
    Create a fresh V6 database or upgrade an existing V2/V3/V4/V5 database.

    V0 -> V6:
        Create the evidence model, review log and record-integrity ledger.

    V0 legacy -> V6:
        Allowed only through the dedicated legacy migration process.

    V2/V3 -> V6:
        Apply the existing V4 migration, then establish a V6 record baseline.

    V4 -> V6:
        Fingerprint every existing durable record and initialize the hash chain.

    V6 -> V6:
        Verify the existing structure without modifying it.

    All schema changes are protected by a savepoint.
    """

    current_version = connection.execute(
        "PRAGMA user_version"
    ).fetchone()[0]

    # -----------------------------------------------------
    # VERSION SAFETY
    # -----------------------------------------------------

    if current_version > STORAGE_SCHEMA_VERSION:
        raise RuntimeError(
            "Database schema is newer than this application."
        )

    # -----------------------------------------------------
    # LEGACY DATABASE SAFETY GUARD
    # -----------------------------------------------------

    legacy_table_exists = connection.execute(
        """
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table'
          AND name = 'tender_candidates'
        """
    ).fetchone() is not None

    if (
        legacy_table_exists
        and not _legacy_migration
        and current_version == 0
    ):
        raise RuntimeError(
            "Legacy database detected. "
            "Use the dedicated legacy migration process."
        )

    if _legacy_migration and not legacy_table_exists:
        raise RuntimeError(
            "Legacy migration requested, but "
            "tender_candidates does not exist."
        )

    if _legacy_migration and current_version != 0:
        raise RuntimeError(
            "Legacy migration requires a V0 database."
        )

    # -----------------------------------------------------
    # V6: VERIFY WITHOUT MODIFYING
    # -----------------------------------------------------

    if current_version == STORAGE_SCHEMA_VERSION:
        _verify_storage_schema(connection)
        return

    # -----------------------------------------------------
    # V5 -> V6: ADD CROSS-SOURCE TENDER EVIDENCE LINKS
    # -----------------------------------------------------

    if current_version == 5:
        connection.execute("SAVEPOINT maziwa_v6_upgrade")
        try:
            _create_sighting_evidence_links_table(connection)
            trigger_definitions = _storage_trigger_definitions()
            for trigger_name in (
                "sighting_evidence_links_no_update",
                "sighting_evidence_links_no_delete",
                "sighting_evidence_links_no_replace",
            ):
                connection.execute(trigger_definitions[trigger_name])

            connection.execute("PRAGMA user_version = 6")
            _verify_storage_schema(connection)
            connection.execute("RELEASE SAVEPOINT maziwa_v6_upgrade")
        except Exception:
            connection.execute("ROLLBACK TO SAVEPOINT maziwa_v6_upgrade")
            connection.execute("RELEASE SAVEPOINT maziwa_v6_upgrade")
            raise
        return

    # -----------------------------------------------------
    # V4 -> V6: CREATE THE BASELINE RECORD-INTEGRITY CHAIN
    # -----------------------------------------------------

    if current_version == 4:
        connection.execute("SAVEPOINT maziwa_v6_from_v4")
        try:
            from maziwa.preservation.record_integrity import (
                append_missing_record_fingerprints,
                create_record_integrity_table,
            )

            create_record_integrity_table(connection)
            trigger_definitions = _storage_trigger_definitions()
            for trigger_name in (
                "record_integrity_no_update",
                "record_integrity_no_delete",
                "record_integrity_no_replace",
                "record_integrity_chain_order",
            ):
                connection.execute(trigger_definitions[trigger_name])

            connection.execute("PRAGMA user_version = 5")
            append_missing_record_fingerprints(connection, origin="BASELINE")

            _create_sighting_evidence_links_table(connection)
            for trigger_name in (
                "sighting_evidence_links_no_update",
                "sighting_evidence_links_no_delete",
                "sighting_evidence_links_no_replace",
            ):
                connection.execute(trigger_definitions[trigger_name])

            connection.execute("PRAGMA user_version = 6")
            _verify_storage_schema(connection)
            connection.execute("RELEASE SAVEPOINT maziwa_v6_from_v4")
        except Exception:
            connection.execute("ROLLBACK TO SAVEPOINT maziwa_v6_from_v4")
            connection.execute("RELEASE SAVEPOINT maziwa_v5_upgrade")
            raise
        return

    # -----------------------------------------------------
    # V3 -> V4 UPGRADE
    # -----------------------------------------------------

    if current_version == 3:

        connection.execute("SAVEPOINT maziwa_schema_setup")

        try:
            # Store the authoritative publication time of the source artifact.
            connection.execute(
                "ALTER TABLE source_acquisitions "
                "ADD COLUMN source_published_at_utc TEXT"
            )

            # Human review decisions are a separate append-only event log.
            _create_deadline_alert_reviews_table(connection)

            # Add only the three V4 review-log protection triggers.
            trigger_definitions = _storage_trigger_definitions()
            for trigger_name in (
                "deadline_alert_reviews_no_update",
                "deadline_alert_reviews_no_delete",
                "deadline_alert_reviews_no_replace",
            ):
                connection.execute(trigger_definitions[trigger_name])

            connection.execute("PRAGMA user_version = 4")

            # Keep the V4 -> V6 upgrade inside this outer savepoint. If the
            # second stage fails, the database returns to its original version.
            create_sighting_tables(connection)
            connection.execute("RELEASE SAVEPOINT maziwa_schema_setup")

        except Exception:
            connection.execute("ROLLBACK TO SAVEPOINT maziwa_schema_setup")
            connection.execute("RELEASE SAVEPOINT maziwa_schema_setup")
            raise

        return

    # -----------------------------------------------------
    # V2 -> V4 UPGRADE
    # -----------------------------------------------------

    if current_version == 2:

        connection.execute("SAVEPOINT maziwa_schema_setup")

        try:
            # V2 already contains the first four evidence tables.
            _create_legacy_metadata_table(connection)

            # V4 records source publication separately from retrieval.
            connection.execute(
                "ALTER TABLE source_acquisitions "
                "ADD COLUMN source_published_at_utc TEXT"
            )

            _create_deadline_alert_reviews_table(connection)

            # V2 may already contain some of the original storage triggers.
            # Preserve existing ones; the final V6 schema verifier checks that
            # every required name has the exact authoritative SQL definition.
            existing_trigger_names = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger'"
                )
            }
            for trigger_name, trigger_sql in _storage_trigger_definitions().items():
                if (
                    trigger_name.startswith("record_integrity_")
                    or trigger_name.startswith("sighting_evidence_links_")
                    or trigger_name in existing_trigger_names
                ):
                    continue
                connection.execute(trigger_sql)

            connection.execute("PRAGMA user_version = 4")

            # Keep the V4 -> V6 upgrade inside this outer savepoint. If the
            # second stage fails, the database returns to its original version.
            create_sighting_tables(connection)
            connection.execute("RELEASE SAVEPOINT maziwa_schema_setup")

        except Exception:
            connection.execute("ROLLBACK TO SAVEPOINT maziwa_schema_setup")
            connection.execute("RELEASE SAVEPOINT maziwa_schema_setup")
            raise

        return

    # -----------------------------------------------------
    # UNSUPPORTED OLDER VERSIONS
    # -----------------------------------------------------

    if current_version != 0:
        raise RuntimeError(
            f"Unsupported database schema version: {current_version}"
        )

    # -----------------------------------------------------
    # V0 -> V6 FRESH INITIALIZATION
    # -----------------------------------------------------

    connection.execute(
        "SAVEPOINT maziwa_schema_setup"
    )

    try:

        # -------------------------------------------------
        # TABLE 1: SOURCE FILES
        # -------------------------------------------------

        connection.execute(
            """
            CREATE TABLE source_files (

                source_id INTEGER PRIMARY KEY,

                source_sha256 TEXT NOT NULL UNIQUE
                    CHECK(
                        length(source_sha256) = 64
                        AND source_sha256 NOT GLOB '*[^0-9a-f]*'
                    ),

                source_size_bytes INTEGER NOT NULL
                    CHECK(
                        typeof(source_size_bytes) = 'integer'
                        AND source_size_bytes >= 0
                    ),

                stored_at_utc TEXT NOT NULL
            )
            """
        )

        # -------------------------------------------------
        # TABLE 2: SOURCE ACQUISITIONS
        # -------------------------------------------------

        connection.execute(
            """
            CREATE TABLE source_acquisitions (

                acquisition_id INTEGER PRIMARY KEY,

                acquisition_key TEXT NOT NULL UNIQUE
                    CHECK(length(trim(acquisition_key)) > 0),

                source_id INTEGER NOT NULL,

                source_file TEXT NOT NULL
                    CHECK(length(trim(source_file)) > 0),

                source_url TEXT,

                source_retrieved_at_utc TEXT,

                source_published_at_utc TEXT,

                source_terms_url TEXT,

                ingested_at_utc TEXT NOT NULL,

                FOREIGN KEY(source_id)
                    REFERENCES source_files(source_id)
                    ON DELETE RESTRICT
            )
            """
        )

        # -------------------------------------------------
        # TABLE 3: TENDER SIGHTINGS
        # -------------------------------------------------

        connection.execute(
            """
            CREATE TABLE tender_sightings (

                sighting_id INTEGER PRIMARY KEY,

                source_id INTEGER NOT NULL,

                source_row INTEGER NOT NULL
                    CHECK(
                        typeof(source_row) = 'integer'
                        AND source_row > 0
                    ),

                tender_ref TEXT NOT NULL
                    CHECK(length(trim(tender_ref)) > 0),

                title TEXT NOT NULL
                    CHECK(length(trim(title)) > 0),

                procuring_entity TEXT,

                procurement_method TEXT,

                procurement_category TEXT,

                published_at TEXT,

                close_at TEXT,

                addendum_added TEXT,

                FOREIGN KEY(source_id)
                    REFERENCES source_files(source_id)
                    ON DELETE RESTRICT,

                UNIQUE(source_id, source_row)
            )
            """
        )

        # -------------------------------------------------
        # TABLE 4: ACQUISITION-SIGHTING LINKS
        # -------------------------------------------------

        connection.execute(
            """
            CREATE TABLE acquisition_sightings (

                acquisition_id INTEGER NOT NULL,

                sighting_id INTEGER NOT NULL,

                PRIMARY KEY(acquisition_id, sighting_id),

                FOREIGN KEY(acquisition_id)
                    REFERENCES source_acquisitions(acquisition_id)
                    ON DELETE RESTRICT,

                FOREIGN KEY(sighting_id)
                    REFERENCES tender_sightings(sighting_id)
                    ON DELETE RESTRICT
            )
            """
        )

        # -------------------------------------------------
        # TABLE 5: LEGACY SIGHTING METADATA
        # -------------------------------------------------

        # Create the table once.
        # Its protection triggers are created centrally below.
        _create_legacy_metadata_table(connection)

        # Create the V4 append-only deadline-review history.
        _create_deadline_alert_reviews_table(connection)

        # Store links between independent tender observations and support files.
        _create_sighting_evidence_links_table(connection)

        # -------------------------------------------------
        # CREATE THE V6 RECORD-INTEGRITY LEDGER
        # -------------------------------------------------

        from maziwa.preservation.record_integrity import (
            append_missing_record_fingerprints,
            create_record_integrity_table,
        )
        create_record_integrity_table(connection)

        # -------------------------------------------------
        # CREATE ALL V6 PROTECTION TRIGGERS
        # -------------------------------------------------

        _create_storage_triggers(connection)

        # -------------------------------------------------
        # SET SCHEMA VERSION AND BASELINE EXISTING RECORDS
        # -------------------------------------------------

        connection.execute("PRAGMA user_version = 6")
        append_missing_record_fingerprints(connection, origin="BASELINE")

        # -------------------------------------------------
        # VERIFY COMPLETE V6 SCHEMA
        # -------------------------------------------------

        _verify_storage_schema(connection)

        # -------------------------------------------------
        # FINALIZE SCHEMA INITIALIZATION
        # -------------------------------------------------

        connection.execute(
            "RELEASE SAVEPOINT maziwa_schema_setup"
        )

    except Exception:

        connection.execute(
            "ROLLBACK TO SAVEPOINT maziwa_schema_setup"
        )

        connection.execute(
            "RELEASE SAVEPOINT maziwa_schema_setup"
        )

        raise

# =========================================================
# 8. V6 SIGHTING STORAGE
# =========================================================

def save_sightings(
    records: list[dict],
    database_path: Path,
    source_file: str,
    source_sha256: str,
    source_size_bytes: int,
    acquisition_key: str,
    source_url: str | None = None,
    source_retrieved_at_utc: str | None = None,
    source_terms_url: str | None = None,
    source_published_at_utc: str | None = None,
) -> tuple[int, int, int, int, int]:
    """
    Save source content, acquisition history and tender sightings.

    Returns:
        sources_inserted
        acquisitions_inserted
        sightings_inserted
        links_inserted
        sightings_skipped

    Acquisition rules:
        - Same acquisition key = retry of an existing acquisition.
        - New acquisition key = a new acquisition event.
        - Identical content reuses the same source file.
        - Existing sightings are never silently overwritten.
    """

    source_file = _required_text(
        source_file,
        "Source filename",
    )

    acquisition_key = _required_text(
        acquisition_key,
        "Acquisition key",
    )

    if not isinstance(source_sha256, str):
        raise ValueError(
            "SHA-256 fingerprint must be text."
        )

    source_sha256 = source_sha256.lower()

    if (
        len(source_sha256) != 64
        or any(
            character not in "0123456789abcdef"
            for character in source_sha256
        )
    ):
        raise ValueError(
            "Invalid SHA-256 fingerprint."
        )

    if (
        isinstance(source_size_bytes, bool)
        or not isinstance(source_size_bytes, int)
        or source_size_bytes < 0
    ):
        raise ValueError(
            "Invalid source file size."
        )

    source_url = _optional_text(
        source_url,
        "Source URL",
    )

    source_retrieved_at_utc = _optional_text(
        source_retrieved_at_utc,
        "Source retrieval timestamp",
    )

    source_terms_url = _optional_text(
        source_terms_url,
        "Source terms URL",
    )

    source_published_at_utc = _optional_text(
        source_published_at_utc,
        "Source publication timestamp",
    )

    for field_name, timestamp in (
        ("Retrieval", source_retrieved_at_utc),
        ("Publication", source_published_at_utc),
    ):
        if timestamp is None:
            continue

        try:
            parsed_timestamp = datetime.fromisoformat(
                timestamp.replace("Z", "+00:00")
            )
        except ValueError as error:
            raise ValueError(
                f"{field_name} timestamp must use ISO-8601."
            ) from error

        if (
            parsed_timestamp.tzinfo is None
            or parsed_timestamp.utcoffset() is None
        ):
            raise ValueError(
                f"{field_name} timestamp must include a timezone."
            )

    connection = connect_database(database_path)

    sources_inserted = 0
    acquisitions_inserted = 0
    sightings_inserted = 0
    links_inserted = 0
    sightings_skipped = 0

    try:

        create_sighting_tables(connection)

        connection.execute("BEGIN IMMEDIATE")

        from maziwa.preservation.record_integrity import (
            append_record_fingerprint,
            verify_record_integrity,
        )
        integrity_state = verify_record_integrity(connection)
        if not integrity_state["ok"]:
            raise RuntimeError(
                "Refusing ingestion because the existing record-integrity "
                f"ledger is invalid: {integrity_state}"
            )

        ingested_at = datetime.now(timezone.utc).isoformat()

        # -------------------------------------------------
        # STEP 1: REGISTER OR REUSE SOURCE FILE
        # -------------------------------------------------

        existing_source = connection.execute(
            """
            SELECT
                source_id,
                source_size_bytes

            FROM source_files

            WHERE source_sha256 = ?
            """,
            (source_sha256,),
        ).fetchone()

        if existing_source is None:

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
                    source_sha256,
                    source_size_bytes,
                    ingested_at,
                ),
            )

            source_id = cursor.lastrowid
            append_record_fingerprint(connection, "source_files", source_id)
            sources_inserted = 1

        else:

            source_id, existing_size = existing_source

            if existing_size != source_size_bytes:
                raise ValueError(
                    "Conflicting source content size."
                )

        # -------------------------------------------------
        # STEP 2: REGISTER OR REUSE ACQUISITION
        # -------------------------------------------------

        existing_acquisition = connection.execute(
            """
            SELECT
                acquisition_id,
                source_id,
                source_file,
                source_url,
                source_retrieved_at_utc,
                source_terms_url,
                source_published_at_utc

            FROM source_acquisitions

            WHERE acquisition_key = ?
            """,
            (acquisition_key,),
        ).fetchone()

        if existing_acquisition is None:

            cursor = connection.execute(
                """
                INSERT INTO source_acquisitions (
                    acquisition_key,
                    source_id,
                    source_file,
                    source_url,
                    source_retrieved_at_utc,
                    source_published_at_utc,
                    source_terms_url,
                    ingested_at_utc
                )

                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    acquisition_key,
                    source_id,
                    source_file,
                    source_url,
                    source_retrieved_at_utc,
                    source_published_at_utc,
                    source_terms_url,
                    ingested_at,
                ),
            )

            acquisition_id = cursor.lastrowid
            append_record_fingerprint(
                connection,
                "source_acquisitions",
                acquisition_id,
            )
            acquisitions_inserted = 1

        else:

            (
                acquisition_id,
                existing_source_id,
                existing_filename,
                existing_url,
                existing_retrieved_at,
                existing_terms_url,
                existing_published_at,
            ) = existing_acquisition

            if existing_source_id != source_id:
                raise ValueError(
                    "Conflicting acquisition metadata: source content."
                )

            if existing_filename != source_file:
                raise ValueError(
                    "Conflicting acquisition metadata: source filename."
                )

            original_metadata = {
                "source_url": existing_url,
                "source_retrieved_at_utc": existing_retrieved_at,
                "source_published_at_utc": existing_published_at,
                "source_terms_url": existing_terms_url,
            }

            incoming_metadata = {
                "source_url": source_url,
                "source_retrieved_at_utc": source_retrieved_at_utc,
                "source_published_at_utc": source_published_at_utc,
                "source_terms_url": source_terms_url,
            }

            for field, incoming_value in incoming_metadata.items():

                if incoming_value is None:
                    continue

                if original_metadata[field] != incoming_value:
                    raise ValueError(
                        f"Conflicting acquisition metadata: {field}"
                    )

        # -------------------------------------------------
        # STEP 3: PROCESS TENDER SIGHTINGS
        # -------------------------------------------------

        for record in records:

            tender_ref = _required_text(
                record.get("tender_ref"),
                "Tender reference",
            )

            title = _required_text(
                record.get("title"),
                "Tender title",
            )

            source_row = record.get("source_row")

            if (
                isinstance(source_row, bool)
                or not isinstance(source_row, int)
                or source_row < 1
            ):
                raise ValueError(
                    "Invalid source row number."
                )

            sighting_values = (
                tender_ref,
                title,
                _database_text(record.get("Pe")),
                _database_text(record.get("Procurement Method")),
                _database_text(record.get("Procurement Category")),
                _database_text(record.get("published_at")),
                _database_text(record.get("close_at")),
                _database_text(record.get("addendum_added")),
            )

            existing_sighting = connection.execute(
                """
                SELECT
                    sighting_id,
                    tender_ref,
                    title,
                    procuring_entity,
                    procurement_method,
                    procurement_category,
                    published_at,
                    close_at,
                    addendum_added

                FROM tender_sightings

                WHERE source_id = ?
                  AND source_row = ?
                """,
                (
                    source_id,
                    source_row,
                ),
            ).fetchone()

            if existing_sighting is None:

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
                        source_row,
                        *sighting_values,
                    ),
                )

                sighting_id = cursor.lastrowid
                append_record_fingerprint(
                    connection,
                    "tender_sightings",
                    sighting_id,
                )
                sightings_inserted += 1

            else:

                sighting_id = existing_sighting[0]
                saved_values = tuple(existing_sighting[1:])

                if saved_values != sighting_values:
                    raise ValueError(
                        "Conflicting sighting data: "
                        f"source row {source_row}"
                    )

                sightings_skipped += 1

            # -------------------------------------------------
            # STEP 4: LINK ACQUISITION TO SIGHTING
            # -------------------------------------------------

            existing_link = connection.execute(
                """
                SELECT 1

                FROM acquisition_sightings

                WHERE acquisition_id = ?
                  AND sighting_id = ?
                """,
                (
                    acquisition_id,
                    sighting_id,
                ),
            ).fetchone()

            if existing_link is None:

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
                append_record_fingerprint(
                    connection,
                    "acquisition_sightings",
                    (acquisition_id, sighting_id),
                )

                links_inserted += 1

        # -------------------------------------------------
        # STEP 5: COMMIT COMPLETE IMPORT
        # -------------------------------------------------

        connection.commit()

    except Exception:

        connection.rollback()
        raise

    finally:

        connection.close()

    return (
        sources_inserted,
        acquisitions_inserted,
        sightings_inserted,
        links_inserted,
        sightings_skipped,
    )


# =========================================================
# 9. CROSS-SOURCE SUPPORTING EVIDENCE REGISTRATION
# =========================================================

def register_sighting_evidence(
    *,
    database_path: Path,
    source_file: str,
    source_sha256: str,
    source_size_bytes: int,
    acquisition_key: str,
    tender_ref: str,
    evidence_role: str,
    link_basis: str,
    link_note: str | None = None,
    source_url: str | None = None,
    source_retrieved_at_utc: str | None = None,
    source_published_at_utc: str | None = None,
    source_terms_url: str | None = None,
) -> dict:
    """
    Register an acquired support document and link it to one existing tender sighting.

    Unlike acquisition_sightings, this relationship deliberately permits the
    evidence document and the tender observation to originate from different
    source files. The tender reference must resolve to exactly one sighting.
    """

    source_file = _required_text(source_file, "Source filename")
    acquisition_key = _required_text(acquisition_key, "Acquisition key")
    tender_ref = _required_text(tender_ref, "Tender reference")
    evidence_role = _required_text(evidence_role, "Evidence role").upper()
    link_basis = _required_text(link_basis, "Evidence link basis")
    link_note = _optional_text(link_note, "Evidence link note")
    source_url = _optional_text(source_url, "Source URL")
    source_retrieved_at_utc = _optional_text(
        source_retrieved_at_utc, "Source retrieval timestamp"
    )
    source_published_at_utc = _optional_text(
        source_published_at_utc, "Source publication timestamp"
    )
    source_terms_url = _optional_text(source_terms_url, "Source terms URL")

    allowed_roles = {
        "TENDER_NOTICE",
        "ADDENDUM",
        "BIDDING_DOCUMENT",
        "OCR_DERIVATIVE",
        "OTHER",
    }
    if evidence_role not in allowed_roles:
        raise ValueError(f"Unsupported evidence role: {evidence_role}")

    if not isinstance(source_sha256, str):
        raise ValueError("SHA-256 fingerprint must be text.")
    source_sha256 = source_sha256.lower()
    if (
        len(source_sha256) != 64
        or any(character not in "0123456789abcdef" for character in source_sha256)
    ):
        raise ValueError("Invalid SHA-256 fingerprint.")

    if (
        isinstance(source_size_bytes, bool)
        or not isinstance(source_size_bytes, int)
        or source_size_bytes < 0
    ):
        raise ValueError("Invalid source file size.")

    for field_name, timestamp in (
        ("Retrieval", source_retrieved_at_utc),
        ("Publication", source_published_at_utc),
    ):
        if timestamp is None:
            continue
        try:
            parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(f"{field_name} timestamp must use ISO-8601.") from error
        if parsed_timestamp.tzinfo is None or parsed_timestamp.utcoffset() is None:
            raise ValueError(f"{field_name} timestamp must include a timezone.")

    connection = connect_database(database_path)
    source_inserted = 0
    acquisition_inserted = 0
    evidence_link_inserted = 0
    result = {}

    try:
        create_sighting_tables(connection)
        connection.execute("BEGIN IMMEDIATE")

        from maziwa.preservation.record_integrity import (
            append_record_fingerprint,
            verify_record_integrity,
        )
        integrity_state = verify_record_integrity(connection)
        if not integrity_state["ok"]:
            raise RuntimeError(
                "Refusing evidence registration because the existing record-integrity "
                f"ledger is invalid: {integrity_state}"
            )

        target_sightings = connection.execute(
            """
            SELECT sighting_id, title
            FROM tender_sightings
            WHERE tender_ref = ?
            ORDER BY sighting_id
            """,
            (tender_ref,),
        ).fetchall()

        if not target_sightings:
            raise ValueError(
                f"No tender sighting found for reference {tender_ref!r}."
            )
        if len(target_sightings) != 1:
            raise ValueError(
                f"Found {len(target_sightings)} sightings for {tender_ref!r}; "
                "refusing an ambiguous evidence link."
            )

        sighting_id, sighting_title = target_sightings[0]

        existing_source = connection.execute(
            """
            SELECT source_id, source_size_bytes
            FROM source_files
            WHERE source_sha256 = ?
            """,
            (source_sha256,),
        ).fetchone()

        if existing_source is None:
            cursor = connection.execute(
                """
                INSERT INTO source_files (
                    source_sha256, source_size_bytes, stored_at_utc
                )
                VALUES (?, ?, ?)
                """,
                (
                    source_sha256,
                    source_size_bytes,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            source_id = cursor.lastrowid
            append_record_fingerprint(connection, "source_files", source_id)
            source_inserted = 1
        else:
            source_id, saved_size = existing_source
            if saved_size != source_size_bytes:
                raise ValueError("Conflicting source content size.")

        acquisition = connection.execute(
            """
            SELECT
                acquisition_id,
                source_id,
                source_file,
                source_url,
                source_retrieved_at_utc,
                source_published_at_utc,
                source_terms_url
            FROM source_acquisitions
            WHERE acquisition_key = ?
            """,
            (acquisition_key,),
        ).fetchone()

        if acquisition is None:
            cursor = connection.execute(
                """
                INSERT INTO source_acquisitions (
                    acquisition_key,
                    source_id,
                    source_file,
                    source_url,
                    source_retrieved_at_utc,
                    source_published_at_utc,
                    source_terms_url,
                    ingested_at_utc
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    acquisition_key,
                    source_id,
                    source_file,
                    source_url,
                    source_retrieved_at_utc,
                    source_published_at_utc,
                    source_terms_url,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            acquisition_id = cursor.lastrowid
            append_record_fingerprint(
                connection, "source_acquisitions", acquisition_id
            )
            acquisition_inserted = 1
        else:
            (
                acquisition_id,
                saved_source_id,
                saved_filename,
                saved_url,
                saved_retrieved_at,
                saved_published_at,
                saved_terms_url,
            ) = acquisition

            if saved_source_id != source_id or saved_filename != source_file:
                raise ValueError("Conflicting acquisition metadata: source identity.")

            saved_metadata = (
                saved_url,
                saved_retrieved_at,
                saved_published_at,
                saved_terms_url,
            )
            incoming_metadata = (
                source_url,
                source_retrieved_at_utc,
                source_published_at_utc,
                source_terms_url,
            )
            for field_name, saved_value, incoming_value in zip(
                (
                    "source_url",
                    "source_retrieved_at_utc",
                    "source_published_at_utc",
                    "source_terms_url",
                ),
                saved_metadata,
                incoming_metadata,
                strict=True,
            ):
                if incoming_value is not None and incoming_value != saved_value:
                    raise ValueError(
                        f"Conflicting acquisition metadata: {field_name}."
                    )

        existing_link = connection.execute(
            """
            SELECT evidence_link_id, link_basis, link_note
            FROM sighting_evidence_links
            WHERE acquisition_id = ?
              AND sighting_id = ?
              AND evidence_role = ?
            """,
            (acquisition_id, sighting_id, evidence_role),
        ).fetchone()

        if existing_link is None:
            cursor = connection.execute(
                """
                INSERT INTO sighting_evidence_links (
                    acquisition_id,
                    sighting_id,
                    evidence_role,
                    link_basis,
                    link_note,
                    linked_at_utc
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    acquisition_id,
                    sighting_id,
                    evidence_role,
                    link_basis,
                    link_note,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            evidence_link_id = cursor.lastrowid
            append_record_fingerprint(
                connection, "sighting_evidence_links", evidence_link_id
            )
            evidence_link_inserted = 1
        else:
            evidence_link_id, saved_basis, saved_note = existing_link
            if saved_basis != link_basis or saved_note != link_note:
                raise ValueError(
                    "Conflicting evidence-link metadata for this acquisition, "
                    "tender sighting and role."
                )

        connection.commit()
        result = {
            "source_id": source_id,
            "source_inserted": source_inserted,
            "acquisition_id": acquisition_id,
            "acquisition_inserted": acquisition_inserted,
            "sighting_id": sighting_id,
            "tender_ref": tender_ref,
            "sighting_title": sighting_title,
            "evidence_link_id": evidence_link_id,
            "evidence_link_inserted": evidence_link_inserted,
        }

    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    return result
