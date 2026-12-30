"""
Maziwa Intelligence Engine
Read-only Evidence Integrity Audit

Verify that every V4 source_files row resolves to the expected
content-addressed object, and report missing, corrupt, and orphaned files.
This audit never writes to the database or evidence store.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SCHEMA_VERSION = 4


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


def audit_evidence(database_path: Path, evidence_root: Path) -> dict:
    """
    Audit registered V4 evidence against its on-disk content-addressed object.

    The SQLite database is opened in read-only mode. Evidence objects are
    opened only for reading. Orphaned objects are reported, never deleted.
    """
    database_path = Path(database_path).expanduser().resolve()
    evidence_root = Path(evidence_root).expanduser().resolve()

    if not database_path.is_file():
        raise FileNotFoundError(database_path)
    if not evidence_root.is_dir():
        raise FileNotFoundError(f"Evidence directory not found: {evidence_root}")

    uri = database_path.as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != _SCHEMA_VERSION:
            raise RuntimeError(
                f"Evidence audit requires V4 database; found version {version}."
            )

        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(source_files)")
        }
        required = {"source_sha256", "source_size_bytes"}
        if not required.issubset(columns):
            raise RuntimeError("V4 source_files table is missing required columns.")

        rows = connection.execute(
            """
            SELECT source_sha256, source_size_bytes
            FROM source_files
            ORDER BY source_sha256
            """
        ).fetchall()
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
        if not isinstance(expected_size, int) or expected_size < 0:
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

    for digest, expected_size in registered.items():
        path = _object_path(evidence_root, digest)
        if not path.is_file():
            missing.append(digest)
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

    # Enumerate files under the canonical object directory. Unexpected
    # paths and unregistered objects are reported, never modified.
    object_root = evidence_root / "sha256"
    orphaned: list[str] = []
    invalid_paths: list[str] = []
    discovered: set[str] = set()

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
            discovered.add(digest)
            if digest not in registered:
                orphaned.append(digest)
    else:
        invalid_paths.append(str(object_root))

    missing.sort()
    orphaned.sort()
    invalid_paths.sort()
    verified.sort()

    ok = not (
        missing or corrupt or size_mismatches
        or orphaned or invalid_paths or invalid_records
    )

    return {
        "ok": ok,
        "schema_version": version,
        "registered_sources": len(rows),
        "registered_fingerprints_valid": len(registered),
        "verified_objects": len(verified),
        "missing_objects": missing,
        "corrupt_objects": corrupt,
        "size_mismatches": size_mismatches,
        "orphaned_objects": orphaned,
        "invalid_database_records": invalid_records,
        "invalid_object_paths": invalid_paths,
        "database_read_only": True,
        "evidence_store_modified": False,
    }
