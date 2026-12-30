"""Tests for Maziwa's read-only evidence integrity audit."""

import hashlib
import sqlite3

from maziwa.preservation.audit import audit_evidence


def _fixture(tmp_path, content=b"preserved evidence"):
    digest = hashlib.sha256(content).hexdigest()
    root = tmp_path / "evidence"
    path = root / "sha256" / digest[:2] / digest[2:4] / digest
    path.parent.mkdir(parents=True)
    path.write_bytes(content)

    database = tmp_path / "maziwa.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            CREATE TABLE source_files (
                source_id INTEGER PRIMARY KEY,
                source_sha256 TEXT NOT NULL,
                source_size_bytes INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO source_files(source_sha256, source_size_bytes) VALUES (?, ?)",
            (digest, len(content)),
        )
        connection.execute("PRAGMA user_version = 4")
    return database, root, path, digest


def test_audit_passes_for_matching_registered_evidence(tmp_path):
    database, root, _, digest = _fixture(tmp_path)

    result = audit_evidence(database, root)

    assert result["ok"] is True
    assert result["registered_sources"] == 1
    assert result["verified_objects"] == 1
    assert result["missing_objects"] == []
    assert result["corrupt_objects"] == []
    assert result["orphaned_objects"] == []
    assert result["database_read_only"] is True
    assert result["evidence_store_modified"] is False
    assert digest in result["verified_objects"] if isinstance(
        result["verified_objects"], list
    ) else result["verified_objects"] == 1


def test_audit_reports_missing_registered_evidence(tmp_path):
    database, root, path, digest = _fixture(tmp_path)
    path.unlink()

    result = audit_evidence(database, root)

    assert result["ok"] is False
    assert result["missing_objects"] == [digest]


def test_audit_reports_corrupt_evidence(tmp_path):
    database, root, path, digest = _fixture(tmp_path)
    path.write_bytes(b"tampered bytes")

    result = audit_evidence(database, root)

    assert result["ok"] is False
    assert result["corrupt_objects"][0]["expected_sha256"] == digest


def test_audit_reports_orphaned_evidence_without_deleting_it(tmp_path):
    database, root, path, _ = _fixture(tmp_path)
    orphan_content = b"unregistered object"
    orphan_digest = hashlib.sha256(orphan_content).hexdigest()
    orphan = root / "sha256" / orphan_digest[:2] / orphan_digest[2:4] / orphan_digest
    orphan.parent.mkdir(parents=True)
    orphan.write_bytes(orphan_content)

    result = audit_evidence(database, root)

    assert result["ok"] is False
    assert result["orphaned_objects"] == [orphan_digest]
    assert orphan.read_bytes() == orphan_content
    assert path.is_file()


def test_audit_reports_size_mismatch_even_when_hash_matches(tmp_path):
    database, root, _, digest = _fixture(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE source_files SET source_size_bytes = source_size_bytes + 1"
        )

    result = audit_evidence(database, root)

    assert result["ok"] is False
    assert result["size_mismatches"][0]["sha256"] == digest


def test_audit_rejects_non_v4_database(tmp_path):
    database, root, _, _ = _fixture(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA user_version = 3")

    import pytest
    with pytest.raises(RuntimeError, match="requires V4"):
        audit_evidence(database, root)
