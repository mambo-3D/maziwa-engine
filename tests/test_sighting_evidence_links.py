"""Tests for cross-source supporting evidence registration."""

import csv
import io
import json
import sqlite3

import pytest

from maziwa.ingestion.sqlite_store import (
    create_sighting_tables,
    register_sighting_evidence,
    save_sightings,
)
from maziwa.preservation.record_integrity import verify_record_integrity
from maziwa.preservation.store import EvidenceStore
from maziwa.reporting.csv_export import write_tender_report
from maziwa.reporting.search import search_tenders


TENDER_REF = "KURA/RMLF/COR/197/2026-2027"


def _seed_tender(database, *, tender_ref=TENDER_REF, source_hash="a" * 64):
    return save_sightings(
        records=[
            {
                "tender_ref": tender_ref,
                "title": "Package 35 Corridor Protection & Axel Load Control",
                "Pe": "Kenya Urban Roads Authority",
                "Procurement Method": "Open Tender",
                "Procurement Category": "Works",
                "published_at": "2026-12-07",
                "close_at": "2026-12-14 10:00:00",
                "addendum_added": "1",
                "source_row": 175,
            }
        ],
        database_path=database,
        source_file="api-tenders.xlsx",
        source_sha256=source_hash,
        source_size_bytes=1234,
        acquisition_key=f"workbook-{source_hash[:8]}",
    )


def _register_notice(database, *, digest="b" * 64, acquisition_key="notice-001"):
    return register_sighting_evidence(
        database_path=database,
        source_file="kura-tender-notice.pdf",
        source_sha256=digest,
        source_size_bytes=4096,
        acquisition_key=acquisition_key,
        tender_ref=TENDER_REF,
        evidence_role="TENDER_NOTICE",
        link_basis=(
            "The exact tender reference appears in the notice and matches "
            "one existing workbook observation."
        ),
        link_note="Page 28 extraction is OCR-derived and requires visual review.",
        source_url="https://tenders.go.ke/example-notice.pdf",
    )


def test_supporting_document_links_across_different_source_files(tmp_path):
    database = tmp_path / "maziwa.db"
    _seed_tender(database)

    result = _register_notice(database)

    connection = sqlite3.connect(database)
    try:
        row = connection.execute(
            """
            SELECT
                link.evidence_role,
                link.link_basis,
                acquisition.source_file,
                acquisition.source_id,
                sighting.source_id
            FROM sighting_evidence_links AS link
            JOIN source_acquisitions AS acquisition
              ON acquisition.acquisition_id = link.acquisition_id
            JOIN tender_sightings AS sighting
              ON sighting.sighting_id = link.sighting_id
            WHERE link.evidence_link_id = ?
            """,
            (result["evidence_link_id"],),
        ).fetchone()

        assert row[0] == "TENDER_NOTICE"
        assert row[2] == "kura-tender-notice.pdf"
        assert row[3] != row[4]
        assert verify_record_integrity(connection)["ok"] is True
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_repeating_the_same_supporting_evidence_is_idempotent(tmp_path):
    database = tmp_path / "maziwa.db"
    _seed_tender(database)

    first = _register_notice(database)
    second = _register_notice(database)

    assert first["source_inserted"] == 1
    assert first["acquisition_inserted"] == 1
    assert first["evidence_link_inserted"] == 1
    assert second["source_inserted"] == 0
    assert second["acquisition_inserted"] == 0
    assert second["evidence_link_inserted"] == 0
    assert first["evidence_link_id"] == second["evidence_link_id"]


def test_unknown_tender_reference_rolls_back_document_registration(tmp_path):
    database = tmp_path / "maziwa.db"
    _seed_tender(database)

    with pytest.raises(ValueError, match="No tender sighting found"):
        register_sighting_evidence(
            database_path=database,
            source_file="unknown.pdf",
            source_sha256="c" * 64,
            source_size_bytes=100,
            acquisition_key="unknown-document",
            tender_ref="KURA/UNKNOWN/001",
            evidence_role="TENDER_NOTICE",
            link_basis="Test basis",
        )

    connection = sqlite3.connect(database)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM source_files"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM source_acquisitions"
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_ambiguous_tender_reference_is_rejected(tmp_path):
    database = tmp_path / "maziwa.db"
    _seed_tender(database, source_hash="a" * 64)
    _seed_tender(database, source_hash="d" * 64)

    with pytest.raises(ValueError, match="refusing an ambiguous evidence link"):
        _register_notice(database)

    connection = sqlite3.connect(database)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM sighting_evidence_links"
        ).fetchone()[0] == 0
    finally:
        connection.close()


def test_evidence_links_are_append_only(tmp_path):
    database = tmp_path / "maziwa.db"
    _seed_tender(database)
    result = _register_notice(database)

    connection = sqlite3.connect(database)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE sighting_evidence_links SET link_note = 'changed' "
                "WHERE evidence_link_id = ?",
                (result["evidence_link_id"],),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "DELETE FROM sighting_evidence_links WHERE evidence_link_id = ?",
                (result["evidence_link_id"],),
            )
    finally:
        connection.close()


def test_v5_database_migrates_to_v6_without_losing_tender_rows(tmp_path):
    database = tmp_path / "maziwa.db"
    _seed_tender(database)

    connection = sqlite3.connect(database)
    try:
        for trigger_name in (
            "sighting_evidence_links_no_update",
            "sighting_evidence_links_no_delete",
            "sighting_evidence_links_no_replace",
        ):
            connection.execute(f'DROP TRIGGER "{trigger_name}"')
        connection.execute("DROP TABLE sighting_evidence_links")
        connection.execute("PRAGMA user_version = 5")
        connection.commit()

        before = connection.execute(
            "SELECT tender_ref, title, source_row FROM tender_sightings"
        ).fetchall()

        create_sighting_tables(connection)

        after = connection.execute(
            "SELECT tender_ref, title, source_row FROM tender_sightings"
        ).fetchall()
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert after == before
        assert verify_record_integrity(connection)["ok"] is True
    finally:
        connection.close()


def test_search_and_csv_expose_verified_supporting_evidence(tmp_path):
    database = tmp_path / "maziwa.db"
    _seed_tender(database)

    evidence_root = tmp_path / "evidence"
    original_notice = tmp_path / "kura-notice.pdf"
    original_notice.write_bytes(b"%PDF-1.7\nverified fictional notice bytes")
    preserved = EvidenceStore(evidence_root).preserve(original_notice)

    register_sighting_evidence(
        database_path=database,
        source_file=preserved.original_filename,
        source_sha256=preserved.sha256,
        source_size_bytes=preserved.size_bytes,
        acquisition_key="verified-notice-001",
        tender_ref=TENDER_REF,
        evidence_role="TENDER_NOTICE",
        link_basis="The tender reference matches the existing observation.",
        link_note="Supporting source is independently hash-verified.",
        source_url="https://example.test/notice.pdf",
    )

    results = search_tenders(
        database,
        query=TENDER_REF,
        evidence_root=evidence_root,
    )

    assert len(results) == 1
    result = results[0]
    assert result["supporting_evidence_count"] == 1
    assert result["supporting_evidence_integrity_status"] == "VERIFIED"
    assert result["supporting_evidence"][0]["evidence_role"] == "TENDER_NOTICE"
    assert result["supporting_evidence"][0]["evidence_integrity_status"] == "VERIFIED"

    exported_evidence = json.loads(result["supporting_evidence_json"])
    assert exported_evidence[0]["source_sha256"] == preserved.sha256
    assert exported_evidence[0]["source_url"] == "https://example.test/notice.pdf"

    output = io.StringIO()
    write_tender_report(results, output)
    csv_row = next(csv.DictReader(io.StringIO(output.getvalue())))

    assert csv_row["supporting_evidence_count"] == "1"
    assert csv_row["supporting_evidence_integrity_status"] == "VERIFIED"
    csv_evidence = json.loads(csv_row["supporting_evidence_json"])
    assert csv_evidence[0]["source_sha256"] == preserved.sha256


def test_search_flags_missing_linked_supporting_evidence(tmp_path):
    database = tmp_path / "maziwa.db"
    _seed_tender(database)
    _register_notice(database)

    results = search_tenders(
        database,
        query=TENDER_REF,
        evidence_root=tmp_path / "empty-evidence",
    )

    assert len(results) == 1
    result = results[0]
    assert result["supporting_evidence_count"] == 1
    assert result["supporting_evidence_integrity_status"] == "ISSUES"
    assert result["supporting_evidence"][0]["evidence_integrity_status"] == "MISSING"
    assert result["human_review_required"] is True
