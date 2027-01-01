"""V6 historical record fingerprint and hash-chain tests."""

import json
import sqlite3

import pytest

from maziwa.ingestion.sqlite_store import create_sighting_tables, save_sightings
from maziwa.preservation.record_integrity import (
    make_integrity_checkpoint,
    verify_integrity_checkpoint,
    verify_record_integrity,
)
from maziwa.reporting.deadline_reviews import record_deadline_alert_review


def _save(database, acquisition_key="acq-001", source_sha256="a" * 64):
    return save_sightings(
        records=[
            {
                "tender_ref": "TEST/V6/001",
                "title": "Fictional bridge maintenance tender",
                "Pe": "Example County",
                "Procurement Method": "Open Tender",
                "Procurement Category": "Works",
                "published_at": "2026-12-20",
                "close_at": "2027-01-20",
                "addendum_added": None,
                "source_row": 2,
            }
        ],
        database_path=database,
        source_file="fixture.xlsx",
        source_sha256=source_sha256,
        source_size_bytes=1024,
        acquisition_key=acquisition_key,
    )


def test_live_ingestion_fingerprints_each_durable_record(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(database)

    connection = sqlite3.connect(database)
    try:
        result = verify_record_integrity(connection)
        assert result["ok"] is True
        assert result["ledger_entries"] == 4
        assert result["record_count"] == 4
        assert connection.execute(
            """
            SELECT record_type, integrity_origin
            FROM record_integrity
            ORDER BY integrity_id
            """
        ).fetchall() == [
            ("source_files", "LIVE"),
            ("source_acquisitions", "LIVE"),
            ("tender_sightings", "LIVE"),
            ("acquisition_sightings", "LIVE"),
        ]
    finally:
        connection.close()


def test_deadline_review_is_also_fingerprinted(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(database)

    review_id = record_deadline_alert_review(
        database,
        event_key="f" * 64,
        review_status="acknowledged",
        reviewer="reviewer-test",
        review_note="Verified against the source.",
    )

    connection = sqlite3.connect(database)
    try:
        assert review_id == 1
        assert connection.execute(
            """
            SELECT record_type, integrity_origin
            FROM record_integrity
            WHERE record_type = 'deadline_alert_reviews'
            """
        ).fetchone() == ("deadline_alert_reviews", "LIVE")
        assert verify_record_integrity(connection)["ok"] is True
    finally:
        connection.close()


def test_v4_to_v6_upgrade_baselines_existing_rows(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(database)

    connection = sqlite3.connect(database)
    try:
        # Recreate a genuine V4 shape by removing V6 ledger and evidence-link objects.
        triggers = connection.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type='trigger' AND name LIKE 'record_integrity_%'
            """
        ).fetchall()
        for (name,) in triggers:
            connection.execute(f'DROP TRIGGER "{name}"')
        connection.execute("DROP TABLE record_integrity")
        for trigger_name in (
            "sighting_evidence_links_no_update",
            "sighting_evidence_links_no_delete",
            "sighting_evidence_links_no_replace",
        ):
            connection.execute(f'DROP TRIGGER "{trigger_name}"')
        connection.execute("DROP TABLE sighting_evidence_links")
        connection.execute("PRAGMA user_version = 4")
        connection.commit()

        create_sighting_tables(connection)

        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert verify_record_integrity(connection)["ok"] is True
        assert {
            row[0]
            for row in connection.execute(
                "SELECT DISTINCT integrity_origin FROM record_integrity"
            )
        } == {"BASELINE"}
    finally:
        connection.close()


def test_audit_detects_historical_row_tampering_after_trigger_bypass(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(database)

    connection = sqlite3.connect(database)
    try:
        # Simulate a privileged edit that bypasses normal append-only protection.
        connection.execute("DROP TRIGGER tender_sightings_no_update")
        connection.execute(
            "UPDATE tender_sightings SET title = ? WHERE tender_ref = ?",
            ("Silently altered title", "TEST/V6/001"),
        )
        connection.commit()

        result = verify_record_integrity(connection)
        assert result["ok"] is False
        assert result["chain_errors"] == []
        assert len(result["mismatched_records"]) == 1
        assert result["mismatched_records"][0]["record_type"] == "tender_sightings"
    finally:
        connection.close()


def test_audit_detects_missing_ledger_entry_and_chain_break(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(database)

    connection = sqlite3.connect(database)
    try:
        # Simulate deletion by an actor who can remove the ledger guard.
        connection.execute("DROP TRIGGER record_integrity_no_delete")
        connection.execute(
            "DELETE FROM record_integrity WHERE record_type = 'tender_sightings'"
        )
        connection.commit()

        result = verify_record_integrity(connection)
        assert result["ok"] is False
        assert len(result["missing_records"]) == 1
        assert any(
            issue["reason"] in {
                "non_contiguous_integrity_id",
                "previous_entry_hash_mismatch",
            }
            for issue in result["chain_errors"]
        )
    finally:
        connection.close()


def test_chain_trigger_rejects_wrong_previous_hash(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(database)

    connection = sqlite3.connect(database)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="chain order"):
            connection.execute(
                """
                INSERT INTO record_integrity (
                    integrity_id, record_type, record_key, record_sha256,
                    previous_entry_sha256, entry_sha256,
                    integrity_origin, recorded_at_utc
                )
                VALUES (5, 'unknown', '[]', ?, NULL, ?, 'LIVE', '2026-12-30T00:00:00+00:00')
                """,
                ("0" * 64, "1" * 64),
            )
    finally:
        connection.close()


def test_detached_checkpoint_anchors_a_verified_chain_prefix(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(database)

    connection = sqlite3.connect(database)
    try:
        checkpoint = make_integrity_checkpoint(connection)
    finally:
        connection.close()

    # A later acquisition extends the ledger without changing the checkpointed prefix.
    _save(database, acquisition_key="acq-002")

    connection = sqlite3.connect(database)
    try:
        summary = verify_record_integrity(connection)
        verified = verify_integrity_checkpoint(checkpoint, summary)
        assert verified["ok"] is True
        assert verified["anchored_entry_count"] == 4

        modified = dict(checkpoint)
        modified["head_entry_sha256"] = "0" * 64
        rejected = verify_integrity_checkpoint(modified, summary)
        assert rejected["ok"] is False
        assert "checkpoint_checksum_mismatch" in rejected["errors"]
    finally:
        connection.close()
