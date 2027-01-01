"""Tests for safe disposable V0-to-V6 migration rehearsals."""

import hashlib
import sqlite3

import pytest

from maziwa.ingestion.rehearsal import rehearse_legacy_migration


LEGACY_SCHEMA = """
CREATE TABLE tender_candidates (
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


def _make_v0_fixture(root):
    database = root / "source-v0.db"
    evidence_root = root / "evidence"
    evidence = b"rehearsal fixture evidence"
    digest = hashlib.sha256(evidence).hexdigest()
    evidence_path = evidence_root / "sha256" / digest[:2] / digest[2:4] / digest
    evidence_path.parent.mkdir(parents=True)
    evidence_path.write_bytes(evidence)

    connection = sqlite3.connect(database)
    connection.execute(LEGACY_SCHEMA)
    connection.execute(
        "INSERT INTO tender_candidates VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "FIXTURE/001",
            "Road resurfacing",
            "Example County",
            "Open Tender",
            "Works",
            "2026-12-01",
            "2027-01-10",
            None,
            "fixture.xlsx",
            digest,
            2,
            None,
            "2026-12-20T08:00:00+00:00",
            "unreviewed",
        ),
    )
    connection.commit()
    connection.close()
    return database, evidence_root


def test_rehearsal_migrates_only_a_verified_disposable_copy(tmp_path):
    database, evidence_root = _make_v0_fixture(tmp_path)
    work_dir = tmp_path / "rehearsals"

    result = rehearse_legacy_migration(database, evidence_root, work_dir)

    assert result["source_schema_version"] == 0
    assert result["source_legacy_rows_unchanged"] == 1
    assert result["rehearsal_schema_version"] == 6
    assert result["migration"]["legacy_records_preserved"] == 1
    assert result["v6_table_counts"] == {
        "sighting_evidence_links": 0,
        "source_files": 1,
        "source_acquisitions": 1,
        "tender_sightings": 1,
        "acquisition_sightings": 1,
        "legacy_sighting_metadata": 1,
        "deadline_alert_reviews": 0,
        "record_integrity": 6,
    }
    assert result["repeat_migration"] == "rejected_without_changes"
    assert result["source_database_unchanged"] is True

    source = sqlite3.connect(database)
    assert source.execute("PRAGMA user_version").fetchone()[0] == 0
    assert source.execute("SELECT COUNT(*) FROM tender_candidates").fetchone()[0] == 1
    source.close()

    rehearsal = sqlite3.connect(result["rehearsal_database"])
    assert rehearsal.execute("PRAGMA user_version").fetchone()[0] == 6
    assert rehearsal.execute("SELECT COUNT(*) FROM tender_candidates").fetchone()[0] == 1
    rehearsal.close()


def test_rehearsal_refuses_to_overwrite_existing_copy(tmp_path):
    database, evidence_root = _make_v0_fixture(tmp_path)
    work_dir = tmp_path / "rehearsals"
    work_dir.mkdir()
    existing = work_dir / "source-v0.rehearsal.sqlite3"
    existing.write_bytes(b"do not overwrite")

    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        rehearse_legacy_migration(database, evidence_root, work_dir)

    assert existing.read_bytes() == b"do not overwrite"


def test_rehearsal_rejects_non_v0_source_without_copying(tmp_path):
    database, evidence_root = _make_v0_fixture(tmp_path)
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA user_version = 3")
    connection.commit()
    connection.close()

    work_dir = tmp_path / "rehearsals"

    with pytest.raises(RuntimeError, match="requires a V0 source"):
        rehearse_legacy_migration(database, evidence_root, work_dir)

    assert not work_dir.exists()
