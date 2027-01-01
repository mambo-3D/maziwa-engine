"""
Maziwa Intelligence Engine
V6 Historical Record Integrity

The integrity ledger fingerprints every durable Maziwa record and links ledger
entries into a SHA-256 chain. It detects record edits, missing ledger entries,
orphaned entries, and broken/reordered chain links.

The ledger lives in the same SQLite database as the records. It is therefore
tamper-evident against accidental edits and partial tampering, not an
independent trust anchor against an attacker who can rewrite the whole file.
Use detached checkpoints stored separately to anchor a known chain prefix.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3

from datetime import datetime, timezone
from typing import Any


RECORD_TABLES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "source_files": (
        ("source_id", "source_sha256", "source_size_bytes", "stored_at_utc"),
        ("source_id",),
    ),
    "source_acquisitions": (
        (
            "acquisition_id",
            "acquisition_key",
            "source_id",
            "source_file",
            "source_url",
            "source_retrieved_at_utc",
            "source_published_at_utc",
            "source_terms_url",
            "ingested_at_utc",
        ),
        ("acquisition_id",),
    ),
    "tender_sightings": (
        (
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
        ),
        ("sighting_id",),
    ),
    "acquisition_sightings": (
        ("acquisition_id", "sighting_id"),
        ("acquisition_id", "sighting_id"),
    ),
    "legacy_sighting_metadata": (
        ("sighting_id", "legacy_table", "legacy_review_status", "migrated_at_utc"),
        ("sighting_id",),
    ),
    "deadline_alert_reviews": (
        ("review_id", "event_key", "review_status", "reviewer", "review_note", "reviewed_at_utc"),
        ("review_id",),
    ),
    "sighting_evidence_links": (
        (
            "evidence_link_id",
            "acquisition_id",
            "sighting_id",
            "evidence_role",
            "link_basis",
            "link_note",
            "linked_at_utc",
        ),
        ("evidence_link_id",),
    ),
    # The preserved V0 table is included when present. Its original values
    # remain part of the historical provenance after V0 -> V6 migration.
    "tender_candidates": (
        (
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
        ),
        ("tender_ref",),
    ),
}

LEDGER_TABLE_SQL = """
CREATE TABLE record_integrity (
    integrity_id INTEGER PRIMARY KEY,
    record_type TEXT NOT NULL CHECK(length(trim(record_type)) > 0),
    record_key TEXT NOT NULL CHECK(length(record_key) > 0),
    record_sha256 TEXT NOT NULL
        CHECK(length(record_sha256) = 64 AND record_sha256 NOT GLOB '*[^0-9a-f]*'),
    previous_entry_sha256 TEXT
        CHECK(
            previous_entry_sha256 IS NULL
            OR (
                length(previous_entry_sha256) = 64
                AND previous_entry_sha256 NOT GLOB '*[^0-9a-f]*'
            )
        ),
    entry_sha256 TEXT NOT NULL
        CHECK(length(entry_sha256) = 64 AND entry_sha256 NOT GLOB '*[^0-9a-f]*'),
    integrity_origin TEXT NOT NULL
        CHECK(integrity_origin IN ('BASELINE', 'LIVE', 'MIGRATED')),
    recorded_at_utc TEXT NOT NULL,
    UNIQUE(record_type, record_key)
)
"""


def record_integrity_trigger_definitions() -> dict[str, str]:
    """Return exact protection trigger definitions for the integrity ledger."""

    return {
        "record_integrity_no_update": """
            CREATE TRIGGER record_integrity_no_update
            BEFORE UPDATE ON record_integrity
            BEGIN
                SELECT RAISE(ABORT, 'Record integrity entries are append-only');
            END
        """,
        "record_integrity_no_delete": """
            CREATE TRIGGER record_integrity_no_delete
            BEFORE DELETE ON record_integrity
            BEGIN
                SELECT RAISE(ABORT, 'Record integrity entries are append-only');
            END
        """,
        "record_integrity_no_replace": """
            CREATE TRIGGER record_integrity_no_replace
            BEFORE INSERT ON record_integrity
            WHEN
                EXISTS (
                    SELECT 1 FROM record_integrity
                    WHERE integrity_id = NEW.integrity_id
                )
                OR EXISTS (
                    SELECT 1 FROM record_integrity
                    WHERE record_type = NEW.record_type
                      AND record_key = NEW.record_key
                )
            BEGIN
                SELECT RAISE(ABORT, 'Record integrity entries are append-only');
            END
        """,
        "record_integrity_chain_order": """
            CREATE TRIGGER record_integrity_chain_order
            BEFORE INSERT ON record_integrity
            WHEN
                NEW.integrity_id != COALESCE(
                    (SELECT MAX(integrity_id) + 1 FROM record_integrity),
                    1
                )
                OR NEW.previous_entry_sha256 IS NOT (
                    SELECT entry_sha256
                    FROM record_integrity
                    ORDER BY integrity_id DESC
                    LIMIT 1
                )
            BEGIN
                SELECT RAISE(ABORT, 'Record integrity chain order is invalid');
            END
        """,
    }


def create_record_integrity_table(connection: sqlite3.Connection) -> None:
    """Create the V6 ledger table and its append-only enforcement triggers."""

    connection.execute(LEDGER_TABLE_SQL)


def _json_value(value: Any) -> Any:
    """Convert SQLite-native values into deterministic JSON-compatible values."""

    if isinstance(value, bytes):
        return {"$bytes_hex": value.hex()}
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Non-finite floating-point values cannot be fingerprinted.")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"Unsupported SQLite value type: {type(value).__name__}")


def _canonical_json(payload: dict[str, Any]) -> bytes:
    """Serialize an object deterministically before hashing it."""

    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _record_key(key_values: tuple[Any, ...]) -> str:
    return json.dumps(
        [_json_value(value) for value in key_values],
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _record_digest(record_type: str, columns: tuple[str, ...], values: tuple[Any, ...]) -> str:
    payload = {
        "record_type": record_type,
        "values": {
            column: _json_value(value)
            for column, value in zip(columns, values, strict=True)
        },
    }
    return _sha256(_canonical_json(payload))


def _entry_digest(
    integrity_id: int,
    record_type: str,
    record_key: str,
    record_sha256: str,
    previous_entry_sha256: str | None,
    integrity_origin: str,
    recorded_at_utc: str,
) -> str:
    payload = {
        "integrity_id": integrity_id,
        "record_type": record_type,
        "record_key": record_key,
        "record_sha256": record_sha256,
        "previous_entry_sha256": previous_entry_sha256,
        "integrity_origin": integrity_origin,
        "recorded_at_utc": recorded_at_utc,
    }
    return _sha256(_canonical_json(payload))


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone() is not None


def append_record_fingerprint(
    connection: sqlite3.Connection,
    record_type: str,
    record_identity: Any,
    *,
    origin: str = "LIVE",
) -> int:
    """
    Fingerprint one already-inserted row and append it to the hash chain.

    Call this inside the same transaction as the business-record INSERT.
    A repeated identical call is idempotent; conflicting ledger state is rejected.
    """

    if origin not in {"BASELINE", "LIVE", "MIGRATED"}:
        raise ValueError("Invalid integrity origin.")

    try:
        columns, key_columns = RECORD_TABLES[record_type]
    except KeyError as error:
        raise ValueError(f"Unsupported integrity record type: {record_type}") from error

    if len(key_columns) == 1:
        key_values = (record_identity,)
    else:
        if not isinstance(record_identity, (tuple, list)) or len(record_identity) != len(key_columns):
            raise ValueError(f"{record_type} identity must contain {len(key_columns)} values.")
        key_values = tuple(record_identity)

    where_sql = " AND ".join(f"{column} = ?" for column in key_columns)
    selected = connection.execute(
        f"SELECT {', '.join(columns)} FROM {record_type} WHERE {where_sql}",
        key_values,
    ).fetchone()

    if selected is None:
        raise ValueError(f"Cannot fingerprint missing {record_type} record: {key_values!r}")

    values = tuple(selected)
    row = dict(zip(columns, values, strict=True))
    canonical_key = _record_key(tuple(row[column] for column in key_columns))
    record_sha256 = _record_digest(record_type, columns, values)

    existing = connection.execute(
        """
        SELECT integrity_id, record_sha256
        FROM record_integrity
        WHERE record_type = ? AND record_key = ?
        """,
        (record_type, canonical_key),
    ).fetchone()

    if existing is not None:
        if existing[1] != record_sha256:
            raise RuntimeError(
                f"Existing integrity fingerprint conflicts with {record_type} {canonical_key}."
            )
        return int(existing[0])

    previous = connection.execute(
        """
        SELECT integrity_id, entry_sha256
        FROM record_integrity
        ORDER BY integrity_id DESC
        LIMIT 1
        """
    ).fetchone()
    integrity_id = int(previous[0]) + 1 if previous else 1
    previous_hash = previous[1] if previous else None
    recorded_at = datetime.now(timezone.utc).isoformat()
    entry_sha256 = _entry_digest(
        integrity_id,
        record_type,
        canonical_key,
        record_sha256,
        previous_hash,
        origin,
        recorded_at,
    )

    connection.execute(
        """
        INSERT INTO record_integrity (
            integrity_id,
            record_type,
            record_key,
            record_sha256,
            previous_entry_sha256,
            entry_sha256,
            integrity_origin,
            recorded_at_utc
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            integrity_id,
            record_type,
            canonical_key,
            record_sha256,
            previous_hash,
            entry_sha256,
            origin,
            recorded_at,
        ),
    )
    return integrity_id


def append_missing_record_fingerprints(
    connection: sqlite3.Connection,
    *,
    origin: str = "BASELINE",
) -> int:
    """
    Fingerprint records that do not yet have a ledger entry.

    This is used only during a controlled V4 -> V6 baseline or legacy migration.
    Normal application writes must fingerprint each new row at insertion time.
    """

    added = 0
    for record_type, (columns, key_columns) in RECORD_TABLES.items():
        if not _table_exists(connection, record_type):
            continue

        order_sql = ", ".join(key_columns)
        rows = connection.execute(
            f"SELECT {', '.join(columns)} FROM {record_type} ORDER BY {order_sql}"
        ).fetchall()

        for values in rows:
            row = dict(zip(columns, tuple(values), strict=True))
            identity_values = tuple(row[column] for column in key_columns)
            identity: Any = identity_values[0] if len(identity_values) == 1 else identity_values
            before = connection.execute(
                """
                SELECT 1 FROM record_integrity
                WHERE record_type = ? AND record_key = ?
                """,
                (record_type, _record_key(identity_values)),
            ).fetchone()
            append_record_fingerprint(
                connection,
                record_type,
                identity,
                origin=origin,
            )
            if before is None:
                added += 1
    return added


def verify_record_integrity(connection: sqlite3.Connection) -> dict[str, Any]:
    """Recompute every record fingerprint and verify the entire ledger chain."""

    if not _table_exists(connection, "record_integrity"):
        return {
            "ok": False,
            "ledger_entries": 0,
            "record_count": 0,
            "missing_records": [],
            "mismatched_records": [],
            "orphaned_entries": [],
            "chain_errors": ["record_integrity_table_missing"],
            "head_entry_sha256": None,
        }

    ledger_rows = connection.execute(
        """
        SELECT
            integrity_id,
            record_type,
            record_key,
            record_sha256,
            previous_entry_sha256,
            entry_sha256,
            integrity_origin,
            recorded_at_utc
        FROM record_integrity
        ORDER BY integrity_id
        """
    ).fetchall()

    ledger_by_record: dict[tuple[str, str], tuple[Any, ...]] = {}
    chain_errors: list[dict[str, Any]] = []
    previous_hash = None
    expected_id = 1

    for row in ledger_rows:
        (
            integrity_id,
            record_type,
            record_key,
            record_sha256,
            previous_entry_sha256,
            entry_sha256,
            integrity_origin,
            recorded_at_utc,
        ) = tuple(row)

        if integrity_id != expected_id:
            chain_errors.append({
                "integrity_id": integrity_id,
                "reason": "non_contiguous_integrity_id",
                "expected_integrity_id": expected_id,
            })
        if previous_entry_sha256 != previous_hash:
            chain_errors.append({
                "integrity_id": integrity_id,
                "reason": "previous_entry_hash_mismatch",
            })
        if integrity_origin not in {"BASELINE", "LIVE", "MIGRATED"}:
            chain_errors.append({
                "integrity_id": integrity_id,
                "reason": "invalid_integrity_origin",
            })

        try:
            expected_entry = _entry_digest(
                int(integrity_id),
                str(record_type),
                str(record_key),
                str(record_sha256),
                previous_entry_sha256,
                str(integrity_origin),
                str(recorded_at_utc),
            )
        except (TypeError, ValueError) as error:
            expected_entry = None
            chain_errors.append({
                "integrity_id": integrity_id,
                "reason": "invalid_ledger_value",
                "detail": str(error),
            })

        if expected_entry != entry_sha256:
            chain_errors.append({
                "integrity_id": integrity_id,
                "reason": "entry_hash_mismatch",
            })

        key = (str(record_type), str(record_key))
        if key in ledger_by_record:
            chain_errors.append({
                "integrity_id": integrity_id,
                "reason": "duplicate_record_ledger_entry",
                "record_type": key[0],
                "record_key": key[1],
            })
        ledger_by_record[key] = tuple(row)
        previous_hash = entry_sha256
        expected_id += 1

    actual_records: dict[tuple[str, str], str] = {}
    missing_records: list[dict[str, str]] = []
    mismatched_records: list[dict[str, str]] = []

    for record_type, (columns, key_columns) in RECORD_TABLES.items():
        if not _table_exists(connection, record_type):
            # tender_candidates is the one optional historical table.
            if record_type == "tender_candidates":
                continue
            chain_errors.append({
                "reason": "record_table_missing",
                "record_type": record_type,
            })
            continue

        order_sql = ", ".join(key_columns)
        rows = connection.execute(
            f"SELECT {', '.join(columns)} FROM {record_type} ORDER BY {order_sql}"
        ).fetchall()

        for raw_values in rows:
            values = tuple(raw_values)
            row = dict(zip(columns, values, strict=True))
            identity = _record_key(tuple(row[column] for column in key_columns))
            key = (record_type, identity)
            digest = _record_digest(record_type, columns, values)
            actual_records[key] = digest

            ledger_row = ledger_by_record.get(key)
            if ledger_row is None:
                missing_records.append({
                    "record_type": record_type,
                    "record_key": identity,
                })
            elif ledger_row[3] != digest:
                mismatched_records.append({
                    "record_type": record_type,
                    "record_key": identity,
                    "expected_sha256": ledger_row[3],
                    "actual_sha256": digest,
                })

    orphaned_entries = [
        {
            "record_type": record_type,
            "record_key": record_key,
            "integrity_id": int(entry[0]),
        }
        for (record_type, record_key), entry in ledger_by_record.items()
        if (record_type, record_key) not in actual_records
    ]

    head = ledger_rows[-1][5] if ledger_rows else None
    checkpoint_heads = {
        str(int(row[0])): row[5]
        for row in ledger_rows
    }
    ok = not (
        missing_records
        or mismatched_records
        or orphaned_entries
        or chain_errors
    )
    return {
        "ok": ok,
        "ledger_entries": len(ledger_rows),
        "record_count": len(actual_records),
        "missing_records": missing_records,
        "mismatched_records": mismatched_records,
        "orphaned_entries": orphaned_entries,
        "chain_errors": chain_errors,
        "head_entry_sha256": head,
        "checkpoint_heads": checkpoint_heads,
    }


def make_integrity_checkpoint(connection: sqlite3.Connection) -> dict[str, Any]:
    """
    Create a detached checkpoint for a verified ledger prefix.

    Store the resulting JSON outside the database, ideally under separate
    write permissions or an independently controlled retention system.
    This plain JSON checkpoint is not digitally signed.
    """

    summary = verify_record_integrity(connection)
    if not summary["ok"]:
        raise RuntimeError("Cannot checkpoint an invalid record-integrity ledger.")

    payload = {
        "format": "maziwa-record-integrity-checkpoint-v1",
        "schema_version": 6,
        "ledger_entry_count": summary["ledger_entries"],
        "head_entry_sha256": summary["head_entry_sha256"],
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    return {
        **payload,
        "checkpoint_sha256": _sha256(_canonical_json(payload)),
    }


def verify_integrity_checkpoint(
    checkpoint: dict[str, Any],
    summary: dict[str, Any],
) -> dict[str, Any]:
    """Verify that a detached checkpoint matches a prefix of the current chain."""

    errors: list[str] = []
    if not isinstance(checkpoint, dict):
        return {"ok": False, "errors": ["checkpoint_must_be_a_json_object"]}

    payload = {
        key: value
        for key, value in checkpoint.items()
        if key != "checkpoint_sha256"
    }
    try:
        actual_checkpoint_hash = _sha256(_canonical_json(payload))
    except (TypeError, ValueError) as error:
        return {"ok": False, "errors": [f"invalid_checkpoint_payload: {error}"]}

    if checkpoint.get("format") != "maziwa-record-integrity-checkpoint-v1":
        errors.append("unsupported_checkpoint_format")
    if checkpoint.get("schema_version") not in {5, 6}:
        errors.append("unsupported_checkpoint_schema_version")
    if not isinstance(checkpoint.get("created_at_utc"), str):
        errors.append("invalid_checkpoint_timestamp")
    if checkpoint.get("checkpoint_sha256") != actual_checkpoint_hash:
        errors.append("checkpoint_checksum_mismatch")

    count = checkpoint.get("ledger_entry_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        errors.append("invalid_checkpoint_entry_count")
        count = -1

    if count > summary.get("ledger_entries", 0):
        errors.append("checkpoint_is_newer_than_database")
    elif count >= 0:
        if count == 0:
            expected_head = None
        else:
            expected_head = None
            # The entry at this position is returned by the audit summary below.
            expected_head = summary.get("checkpoint_heads", {}).get(str(count))
        if expected_head != checkpoint.get("head_entry_sha256"):
            errors.append("checkpoint_chain_head_mismatch")

    return {
        "ok": not errors,
        "errors": errors,
        "anchored_entry_count": count if count >= 0 else None,
    }
