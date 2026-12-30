"""
Maziwa Intelligence Engine
Read-only Evidence Integrity Audit

Verify registered evidence objects, database integrity, foreign keys,
record fingerprints, the append-only integrity chain, and storage triggers.
Report valid unregistered objects as warnings; never delete or repair evidence.

The in-database ledger is tamper-evident, not an independent trust anchor.
A detached checkpoint can anchor a chain prefix when stored separately.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from maziwa.ingestion.sqlite_store import _verify_storage_schema
from maziwa.preservation.record_integrity import (
    verify_integrity_checkpoint,
    verify_record_integrity,
)


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SCHEMA_VERSION = 5


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _object_path(root: Path, digest: str) -> Path:
    return root / "sha256" / digest[:2] / digest[2:4] / digest


def audit_evidence(
    database_path: Path,
    evidence_root: Path,
    checkpoint_path: Path | None = None,
) -> dict:
    """
    Audit registered V5 evidence and database enforcement structures.

    The database is opened read-only. Evidence objects and an optional detached
    checkpoint are opened only for reading. Valid objects absent from this
    database are warnings, not integrity failures: another database or an
    interrupted import may legitimately refer to them.
    """
    database_path = Path(database_path).expanduser().resolve()
    evidence_root = Path(evidence_root).expanduser().resolve()
    checkpoint_path = (
        Path(checkpoint_path).expanduser().resolve()
        if checkpoint_path is not None
        else None
    )

    if not database_path.is_file():
        raise FileNotFoundError(database_path)
    if not evidence_root.is_dir():
        raise FileNotFoundError(f"Evidence directory not found: {evidence_root}")

    uri = database_path.as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("BEGIN")

    schema_errors: list[str] = []
    integrity_errors: list[str] = []
    foreign_key_violations: list[dict] = []
    rows: list[tuple] = []
    version = None
    record_integrity: dict = {
        "ok": False,
        "ledger_entries": 0,
        "record_count": 0,
        "missing_records": [],
        "mismatched_records": [],
        "orphaned_entries": [],
        "chain_errors": ["record_integrity_not_checked"],
        "head_entry_sha256": None,
        "checkpoint_heads": {},
    }

    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != _SCHEMA_VERSION:
            raise RuntimeError(
                f"Evidence audit requires V5 database; found version {version}."
            )

        # Verify required tables, columns, and exact trigger definitions.
        try:
            _verify_storage_schema(connection)
        except (RuntimeError, sqlite3.Error) as error:
            schema_errors.append(str(error))

        try:
            record_integrity = verify_record_integrity(connection)
        except (RuntimeError, sqlite3.Error, TypeError, ValueError) as error:
            record_integrity["ok"] = False
            record_integrity["chain_errors"].append(
                f"record_integrity_verification_error: {error}"
            )

        integrity_results = [
            row[0] for row in connection.execute("PRAGMA integrity_check")
        ]
        if integrity_results != ["ok"]:
            integrity_errors.extend(str(item) for item in integrity_results)

        for table_name, rowid, parent, foreign_key_id in connection.execute(
            "PRAGMA foreign_key_check"
        ):
            foreign_key_violations.append({
                "table": table_name,
                "rowid": rowid,
                "parent": parent,
                "foreign_key_id": foreign_key_id,
            })

        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(source_files)")
        }
        required = {"source_sha256", "source_size_bytes"}
        if required.issubset(columns):
            rows = connection.execute(
                """
                SELECT source_sha256, source_size_bytes
                FROM source_files
                ORDER BY source_sha256
                """
            ).fetchall()
        else:
            schema_errors.append(
                "source_files table is missing required audit columns."
            )
    finally:
        connection.close()

    registered: dict[str, int] = {}
    invalid_records: list[dict] = []
    for digest, expected_size in rows:
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            invalid_records.append({
                "sha256": digest,
                "reason": "invalid_sha256",
            })
            continue
        if digest in registered:
            invalid_records.append({
                "sha256": digest,
                "reason": "duplicate_source_fingerprint",
            })
            continue
        if (
            isinstance(expected_size, bool)
            or not isinstance(expected_size, int)
            or expected_size < 0
        ):
            invalid_records.append({
                "sha256": digest,
                "reason": "invalid_source_size",
            })
            continue
        registered[digest] = expected_size

    missing: list[str] = []
    corrupt: list[dict] = []
    size_mismatches: list[dict] = []
    verified: list[str] = []
    invalid_paths: list[str] = []

    for digest, expected_size in registered.items():
        path = _object_path(evidence_root, digest)

        # Never follow a symlink while verifying a registered evidence object.
        if path.is_symlink():
            invalid_paths.append(str(path))
            continue
        if not path.exists():
            missing.append(digest)
            continue
        if not path.is_file():
            invalid_paths.append(str(path))
            continue

        actual_hash, actual_size = _hash_file(path)
        if actual_hash != digest:
            corrupt.append({
                "expected_sha256": digest,
                "actual_sha256": actual_hash,
                "path": str(path),
            })
            continue
        if actual_size != expected_size:
            size_mismatches.append({
                "sha256": digest,
                "expected_size_bytes": expected_size,
                "actual_size_bytes": actual_size,
            })
            continue
        verified.append(digest)

    # Enumerate canonical objects. Unregistered objects are not deleted and
    # do not fail this database-scoped integrity check.
    object_root = evidence_root / "sha256"
    unregistered: list[str] = []

    if object_root.exists():
        for path in object_root.rglob("*"):
            if not path.is_file() and not path.is_symlink():
                continue

            relative = path.relative_to(object_root).parts
            if (
                len(relative) != 3
                or not re.fullmatch(r"[0-9a-f]{2}", relative[0])
                or not re.fullmatch(r"[0-9a-f]{2}", relative[1])
                or not _SHA256_RE.fullmatch(relative[2])
                or relative[2][:2] != relative[0]
                or relative[2][2:4] != relative[1]
                or path.is_symlink()
            ):
                invalid_paths.append(str(path))
                continue

            digest = relative[2]
            if digest not in registered:
                unregistered.append(digest)
    else:
        invalid_paths.append(str(object_root))

    missing.sort()
    unregistered.sort()
    invalid_paths = sorted(set(invalid_paths))
    verified.sort()

    warnings = []
    if unregistered:
        warnings.append("unregistered_evidence_objects_present")

    checkpoint_result = {
        "provided": checkpoint_path is not None,
        "ok": None,
        "errors": [],
        "anchored_entry_count": None,
    }
    if checkpoint_path is not None:
        try:
            checkpoint_payload = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            checkpoint_result = {
                "provided": True,
                **verify_integrity_checkpoint(checkpoint_payload, record_integrity),
            }
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
            checkpoint_result = {
                "provided": True,
                "ok": False,
                "errors": [f"checkpoint_read_error: {error}"],
                "anchored_entry_count": None,
            }
    else:
        warnings.append("no_detached_integrity_checkpoint_provided")

    # The per-entry lookup map is an internal checkpoint aid, not audit output.
    record_integrity.pop("checkpoint_heads", None)

    ok = not (
        missing
        or corrupt
        or size_mismatches
        or invalid_paths
        or invalid_records
        or schema_errors
        or integrity_errors
        or foreign_key_violations
        or not record_integrity.get("ok", False)
        or checkpoint_result.get("ok") is False
    )

    return {
        "ok": ok,
        "schema_version": version,
        "integrity_check": "ok" if not integrity_errors else integrity_errors,
        "foreign_key_violations": foreign_key_violations,
        "schema_errors": schema_errors,
        "registered_sources": len(rows),
        "registered_fingerprints_valid": len(registered),
        "verified_objects": len(verified),
        "missing_objects": missing,
        "corrupt_objects": corrupt,
        "size_mismatches": size_mismatches,
        "unregistered_objects": unregistered,
        "invalid_database_records": invalid_records,
        "invalid_object_paths": invalid_paths,
        "warnings": warnings,
        "record_integrity": record_integrity,
        "detached_checkpoint": checkpoint_result,
        "record_fingerprint_verification": (
            "verified_against_v5_record_integrity_ledger"
            if record_integrity.get("ok")
            else "failed"
        ),
        "database_read_only": True,
        "evidence_store_modified": False,
    }
