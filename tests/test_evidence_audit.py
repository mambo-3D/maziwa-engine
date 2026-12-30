"""Tests for Maziwa's read-only evidence integrity audit."""

import hashlib
import json
import sqlite3

from maziwa.ingestion.sqlite_store import create_sighting_tables
from maziwa.preservation.audit import audit_evidence
from maziwa.preservation.record_integrity import (
    append_missing_record_fingerprints,
    make_integrity_checkpoint,
)


def _fixture(tmp_path, content=b"preserved evidence"):
    digest = hashlib.sha256(content).hexdigest()
    root = tmp_path / "evidence"
    path = root / "sha256" / digest[:2] / digest[2:4] / digest
    path.parent.mkdir(parents=True)
    path.write_bytes(content)

    database = tmp_path / "maziwa.db"
    with sqlite3.connect(database) as connection:
        create_sighting_tables(connection)
        connection.execute(
            """
            INSERT INTO source_files (
                source_sha256, source_size_bytes, stored_at_utc
            )
            VALUES (?, ?, ?)
            """,
            (digest, len(content), "2026-12-30T00:00:00+00:00"),
        )
        append_missing_record_fingerprints(connection, origin="BASELINE")
    return database, root, path, digest


def test_audit_passes_for_matching_registered_evidence(tmp_path):
    database, root, _, digest = _fixture(tmp_path)

    result = audit_evidence(database, root)

    assert result["ok"] is True
    assert result["registered_sources"] == 1
    assert result["verified_objects"] == 1
    assert result["missing_objects"] == []
    assert result["corrupt_objects"] == []
    assert result["unregistered_objects"] == []
    assert result["schema_errors"] == []
    assert result["integrity_check"] == "ok"
    assert result["foreign_key_violations"] == []
    assert result["database_read_only"] is True
    assert result["evidence_store_modified"] is False
    assert result["verified_objects"] == 1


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

    assert result["ok"] is True
    assert result["unregistered_objects"] == [orphan_digest]
    assert "unregistered_evidence_objects_present" in result["warnings"]
    assert orphan.read_bytes() == orphan_content
    assert path.is_file()


def test_audit_reports_size_mismatch_even_when_hash_matches(tmp_path):
    database, root, _, digest = _fixture(tmp_path)
    with sqlite3.connect(database) as connection:
        # Simulate tampering by first removing the append-only update guard.
        connection.execute("DROP TRIGGER source_files_no_update")
        connection.execute(
            "UPDATE source_files SET source_size_bytes = source_size_bytes + 1"
        )

    result = audit_evidence(database, root)

    assert result["ok"] is False
    assert result["size_mismatches"][0]["sha256"] == digest
    assert any(
        "source_files_no_update" in error
        for error in result["schema_errors"]
    )


def test_audit_rejects_non_v5_database(tmp_path):
    database, root, _, _ = _fixture(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA user_version = 3")

    import pytest
    with pytest.raises(RuntimeError, match="requires V5"):
        audit_evidence(database, root)



def test_audit_detects_missing_storage_protection_trigger_after_tamper(tmp_path):
    database, root, _, _ = _fixture(tmp_path)

    # Simulate an attacker removing the update guard and changing a deadline.
    with sqlite3.connect(database) as connection:
        connection.execute("DROP TRIGGER tender_sightings_no_update")
        source_id = connection.execute(
            "SELECT source_id FROM source_files"
        ).fetchone()[0]
        connection.execute(
            """
            INSERT INTO tender_sightings (
                source_id, source_row, tender_ref, title, close_at
            )
            VALUES (?, 2, ?, ?, ?)
            """,
            (source_id, "TEST/001", "Fictional road works", "2027-01-15"),
        )
        connection.execute(
            "UPDATE tender_sightings SET close_at = ? WHERE tender_ref = ?",
            ("2027-02-15", "TEST/001"),
        )

    result = audit_evidence(database, root)

    assert result["ok"] is False
    assert any(
        "tender_sightings_no_update" in error
        for error in result["schema_errors"]
    )
    assert result["record_fingerprint_verification"] == "failed"
    assert result["record_integrity"]["ok"] is False


def test_audit_does_not_count_registered_symlink_as_verified(tmp_path):
    database, root, path, _ = _fixture(tmp_path)
    original = tmp_path / "external-evidence"
    original.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(original)

    result = audit_evidence(database, root)

    assert result["ok"] is False
    assert result["verified_objects"] == 0
    assert str(path) in result["invalid_object_paths"]


def test_audit_checks_foreign_key_consistency(tmp_path):
    database, root, _, _ = _fixture(tmp_path)

    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            INSERT INTO tender_sightings (
                source_id, source_row, tender_ref, title
            )
            VALUES (9999, 2, 'BROKEN/001', 'Fictional broken reference')
            """
        )

    result = audit_evidence(database, root)

    assert result["ok"] is False
    assert result["foreign_key_violations"]



def test_audit_accepts_and_checks_a_detached_checkpoint(tmp_path):
    database, root, _, _ = _fixture(tmp_path)
    checkpoint_path = tmp_path / "independent-checkpoint.json"

    # Export the verified ledger head to a separate file.
    with sqlite3.connect(database) as connection:
        checkpoint = make_integrity_checkpoint(connection)
    checkpoint_path.write_text(
        json.dumps(checkpoint, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    result = audit_evidence(database, root, checkpoint_path=checkpoint_path)
    assert result["ok"] is True
    assert result["detached_checkpoint"]["provided"] is True
    assert result["detached_checkpoint"]["ok"] is True

    # A checkpoint that no longer matches its own contents must fail closed.
    checkpoint["head_entry_sha256"] = "0" * 64
    checkpoint_path.write_text(json.dumps(checkpoint), encoding="utf-8")
    rejected = audit_evidence(database, root, checkpoint_path=checkpoint_path)
    assert rejected["ok"] is False
    assert "checkpoint_checksum_mismatch" in rejected["detached_checkpoint"]["errors"]
