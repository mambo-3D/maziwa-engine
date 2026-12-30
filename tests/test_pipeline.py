"""Integration tests for the preserve -> extract -> store pipeline."""

import sqlite3

import pytest
from openpyxl import Workbook

from maziwa.pipeline import ingest_excel_workbook
from maziwa.reporting.search import search_tenders


HEADERS = [
    "tender_ref",
    "title",
    "Pe",
    "Procurement Method",
    "Procurement Category",
    "close_at",
    "published_at",
    "addendum_added",
]


def _workbook(path, close_at="2027-01-15"):
    """Create a small fictional workbook for isolated integration tests."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(HEADERS)
    sheet.append([
        "TEST/ROAD/001",
        "Grading of rural access road",
        "Example County",
        "Open Tender",
        "Works",
        close_at,
        "2026-12-20",
        "No",
    ])
    sheet.append([
        "TEST/WATER/002",
        "Supply of water tanks",
        "Sample Municipality",
        "Open Tender",
        "Goods",
        "2027-01-20",
        "2026-12-21",
        "No",
    ])
    workbook.save(path)
    workbook.close()


def test_pipeline_preserves_extracts_stores_and_searches(tmp_path):
    source = tmp_path / "authorized-source.xlsx"
    evidence_root = tmp_path / "evidence"
    database = tmp_path / "maziwa.db"
    _workbook(source)
    original_bytes = source.read_bytes()

    result = ingest_excel_workbook(
        source,
        evidence_root=evidence_root,
        database_path=database,
        acquisition_key="fixture-acquisition-001",
        source_url="https://example.invalid/fictional-tender.xlsx",
        source_retrieved_at_utc="2026-12-26T10:00:00+00:00",
        source_terms_url="https://example.invalid/terms",
    )

    assert result.candidates_found == 1
    assert result.sources_inserted == 1
    assert result.acquisitions_inserted == 1
    assert result.sightings_inserted == 1
    assert result.links_inserted == 1
    assert result.sightings_skipped == 0

    # Original input is untouched and the preserved copy is byte-identical.
    assert source.read_bytes() == original_bytes
    assert result.evidence.storage_path.read_bytes() == original_bytes
    assert result.evidence.duplicate is False

    # Search returns the record with its evidence fingerprint.
    found = search_tenders(database, query="rural access road")
    assert len(found) == 1
    assert found[0]["tender_ref"] == "TEST/ROAD/001"
    assert found[0]["source_sha256"] == result.evidence.sha256
    assert found[0]["acquisition_count"] == 1
    assert found[0]["road_work_classification"] == "DIRECT_ROAD_WORK"
    assert found[0]["road_work_classification_basis"] == "TITLE_ONLY"
    assert found[0]["road_work_review_required"] is True


def test_same_acquisition_key_is_a_safe_retry(tmp_path):
    source = tmp_path / "authorized-source.xlsx"
    _workbook(source)
    options = {
        "evidence_root": tmp_path / "evidence",
        "database_path": tmp_path / "maziwa.db",
        "acquisition_key": "same-event",
    }

    first = ingest_excel_workbook(source, **options)
    second = ingest_excel_workbook(source, **options)

    assert first.evidence.sha256 == second.evidence.sha256
    assert second.evidence.duplicate is True
    assert second.sources_inserted == 0
    assert second.acquisitions_inserted == 0
    assert second.sightings_inserted == 0
    assert second.links_inserted == 0
    assert second.sightings_skipped == 1

    results = search_tenders(options["database_path"], query="TEST/ROAD/001")
    assert len(results) == 1
    assert results[0]["acquisition_count"] == 1


def test_new_acquisition_key_records_a_new_acquisition(tmp_path):
    source = tmp_path / "authorized-source.xlsx"
    _workbook(source)
    options = {
        "evidence_root": tmp_path / "evidence",
        "database_path": tmp_path / "maziwa.db",
    }

    ingest_excel_workbook(source, acquisition_key="event-one", **options)
    second = ingest_excel_workbook(source, acquisition_key="event-two", **options)

    assert second.evidence.duplicate is True
    assert second.sources_inserted == 0
    assert second.acquisitions_inserted == 1
    assert second.sightings_inserted == 0
    assert second.links_inserted == 1
    assert second.sightings_skipped == 1

    results = search_tenders(options["database_path"], query="TEST/ROAD/001")
    assert results[0]["acquisition_count"] == 2


def test_corrupt_existing_evidence_is_rejected_before_database_write(tmp_path):
    source = tmp_path / "authorized-source.xlsx"
    _workbook(source)

    from hashlib import sha256

    digest = sha256(source.read_bytes()).hexdigest()
    stored = (
        tmp_path / "evidence" / "sha256"
        / digest[:2] / digest[2:4] / digest
    )
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"tampered evidence")

    database = tmp_path / "maziwa.db"

    with pytest.raises(ValueError, match="integrity verification"):
        ingest_excel_workbook(
            source,
            evidence_root=tmp_path / "evidence",
            database_path=database,
            acquisition_key="must-not-be-written",
        )

    assert not database.exists()


def test_invalid_acquisition_key_is_rejected(tmp_path):
    source = tmp_path / "authorized-source.xlsx"
    _workbook(source)

    with pytest.raises(ValueError, match="acquisition_key"):
        ingest_excel_workbook(
            source,
            evidence_root=tmp_path / "evidence",
            database_path=tmp_path / "maziwa.db",
            acquisition_key="   ",
        )


def test_amended_tender_survives_two_complete_ingestion_events(tmp_path):
    """
    Verify that two acquisitions preserve both tender observations
    and that reporting identifies the amended deadline.
    """
    original_source = tmp_path / "original.xlsx"
    amended_source = tmp_path / "amended.xlsx"
    evidence_root = tmp_path / "evidence"
    database = tmp_path / "maziwa.db"

    # Create two separate source files with different deadlines.
    _workbook(original_source, close_at="2027-01-15")
    _workbook(amended_source, close_at="2027-01-20")

    original_bytes = original_source.read_bytes()
    amended_bytes = amended_source.read_bytes()

    # First acquisition: original deadline.
    first = ingest_excel_workbook(
        original_source,
        evidence_root=evidence_root,
        database_path=database,
        acquisition_key="amendment-event-one",
        source_published_at_utc="2026-12-20T08:00:00+00:00",
    )

    # Second acquisition: amended deadline.
    second = ingest_excel_workbook(
        amended_source,
        evidence_root=evidence_root,
        database_path=database,
        acquisition_key="amendment-event-two",
        source_published_at_utc="2026-12-22T08:00:00+00:00",
    )

    # Both source files must have independent evidence fingerprints.
    assert first.evidence.sha256 != second.evidence.sha256

    # Both acquisitions must preserve their original evidence.
    assert first.evidence.storage_path.read_bytes() == original_bytes
    assert second.evidence.storage_path.read_bytes() == amended_bytes

    assert first.acquisitions_inserted == 1
    assert second.acquisitions_inserted == 1

    # Each acquisition should create a new observation.
    assert first.sightings_inserted == 1
    assert second.sightings_inserted == 1

    # Latest view must show the amended deadline.
    latest = search_tenders(
        database,
        query="TEST/ROAD/001",
    )

    assert len(latest) == 1
    assert latest[0]["close_at"] == "2027-01-20"
    assert latest[0]["previous_close_at"] == "2027-01-15"
    assert latest[0]["deadline_changed"] == 1

    # Full history must preserve both observations and their evidence links.
    history = search_tenders(
        database,
        query="TEST/ROAD/001",
        include_history=True,
    )

    assert len(history) == 2
    assert {
        observation["close_at"]
        for observation in history
    } == {
        "2027-01-15",
        "2027-01-20",
    }
    assert {
        observation["source_sha256"]
        for observation in history
    } == {
        first.evidence.sha256,
        second.evidence.sha256,
    }

