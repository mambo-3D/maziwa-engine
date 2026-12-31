"""Tests for the read-only procurement CSV report command."""
import csv
import hashlib
import io

import pytest

from maziwa.ingestion.sqlite_store import save_sightings
from maziwa.reporting.csv_export import write_tender_report
from report_tenders import main


def _make_database(path):
    content = b"fictional source evidence for report tests"
    digest = hashlib.sha256(content).hexdigest()
    evidence_root = path.parent / "evidence"
    object_path = (
        evidence_root / "sha256" / digest[:2] / digest[2:4] / digest
    )
    object_path.parent.mkdir(parents=True)
    object_path.write_bytes(content)

    record = {
        "tender_ref": "TEST/ROAD/CSV-001",
        "title": "Repair of rural access road",
        "Pe": "Example County",
        "Procurement Method": "Open Tender",
        "Procurement Category": "Works",
        "published_at": "2026-12-20",
        "close_at": "2027-01-15",
        "addendum_added": "No",
        "source_row": 2,
    }
    save_sightings(
        records=[record],
        database_path=path,
        source_file="fictional-source.xlsx",
        source_sha256=digest,
        source_size_bytes=len(content),
        acquisition_key="csv-report-fixture",
        source_url="https://example.invalid/notice.xlsx",
        source_retrieved_at_utc="2026-12-20T10:00:00+00:00",
        source_terms_url="https://example.invalid/terms",
    )
    return evidence_root


def test_csv_report_includes_provenance_and_review_signal():
    output = io.StringIO()
    count = write_tender_report(
        [{
            "tender_ref": "TEST/ROAD/CSV-001",
            "title": "Repair of rural access road",
            "road_work_classification": "DIRECT_ROAD_WORK",
            "road_work_reason": "A road asset is closely associated with a road-specific works action.",
            "road_work_classification_basis": "TITLE_ONLY",
            "road_work_review_required": True,
            "deadline_changed": 1,
            "source_sha256": "9" * 64,
            "acquisition_count": 2,
            "source_file": "official-notice.xlsx",
            "source_url": "https://example.invalid/official-notice.xlsx",
            "source_row": 7,
            "tender_status": "OPEN",
            "deadline_alert_event_key": "e" * 64,
            "deadline_alert_pending": True,
            "deadline_alert_review_status": None,
            "chronology_basis_confidence": "HIGH",
            "is_latest": None,
            "latest_status": "UNRESOLVED",
        }],
        output,
    )
    rows = list(csv.DictReader(io.StringIO(output.getvalue())))
    assert count == 1
    assert rows[0]["tender_ref"] == "TEST/ROAD/CSV-001"
    assert rows[0]["road_work_classification"] == "DIRECT_ROAD_WORK"
    assert rows[0]["road_work_classification_basis"] == "TITLE_ONLY"
    assert rows[0]["road_work_review_required"] == "yes"
    assert rows[0]["deadline_changed"] == "1"
    assert rows[0]["human_review_required"] == "yes"
    assert rows[0]["source_sha256"] == "9" * 64
    assert rows[0]["acquisition_count"] == "2"
    assert rows[0]["source_file"] == "official-notice.xlsx"
    assert rows[0]["source_url"] == "https://example.invalid/official-notice.xlsx"
    assert rows[0]["source_row"] == "7"
    assert rows[0]["tender_status"] == "OPEN"
    assert rows[0]["deadline_alert_event_key"] == "e" * 64
    assert rows[0]["deadline_alert_pending"] == "yes"
    assert rows[0]["human_review_required"] == "yes"
    assert rows[0]["chronology_basis_confidence"] == "HIGH"
    assert rows[0]["is_latest"] == ""
    assert rows[0]["latest_status"] == "UNRESOLVED"


def test_csv_report_escapes_spreadsheet_formula_like_text():
    output = io.StringIO()
    write_tender_report(
        [{
            "tender_ref": "REF-001",
            "title": " =HYPERLINK(\"https://example.invalid\", \"open\")",
        }],
        output,
    )
    rows = list(csv.DictReader(io.StringIO(output.getvalue())))
    assert rows[0]["title"].startswith("' =HYPERLINK(")


def test_report_cli_exports_csv_without_modifying_database(tmp_path):
    database = tmp_path / "maziwa.db"
    destination = tmp_path / "procurement-report.csv"
    evidence_root = _make_database(database)
    database_before = database.read_bytes()
    result = main([
        "--database", str(database),
        "--evidence-root", str(evidence_root),
        "--query", "rural access road",
        "--output", str(destination),
    ])
    with destination.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    assert result == 0
    assert len(rows) == 1
    assert rows[0]["tender_ref"] == "TEST/ROAD/CSV-001"
    assert rows[0]["road_work_review_required"] == "yes"
    assert rows[0]["human_review_required"] == "yes"
    assert rows[0]["evidence_integrity_status"] == "VERIFIED"
    assert database.read_bytes() == database_before


def test_report_cli_supports_open_tenders_and_provenance(tmp_path):
    database = tmp_path / "maziwa.db"
    destination = tmp_path / "open-tenders.csv"
    evidence_root = _make_database(database)
    database_before = database.read_bytes()
    result = main([
        "--database", str(database),
        "--evidence-root", str(evidence_root),
        "--open-tenders",
        "--as-of", "2027-01-15",
        "--output", str(destination),
    ])
    with destination.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    assert result == 0
    assert len(rows) == 1
    assert rows[0]["tender_status"] == "OPEN"
    assert rows[0]["source_file"] == "fictional-source.xlsx"
    assert rows[0]["source_url"] == "https://example.invalid/notice.xlsx"
    assert rows[0]["source_row"] == "2"
    assert database.read_bytes() == database_before


def test_report_cli_requires_as_of_for_open_tender_mode(tmp_path):
    database = tmp_path / "maziwa.db"
    evidence_root = _make_database(database)
    with pytest.raises(SystemExit):
        main([
            "--database", str(database),
            "--evidence-root", str(evidence_root),
            "--open-tenders",
        ])


def test_report_cli_refuses_to_overwrite_existing_file(tmp_path):
    database = tmp_path / "maziwa.db"
    destination = tmp_path / "existing-report.csv"
    evidence_root = _make_database(database)
    destination.write_text("keep this report", encoding="utf-8")
    with pytest.raises(FileExistsError):
        main([
            "--database", str(database),
            "--evidence-root", str(evidence_root),
            "--output", str(destination),
        ])
    assert destination.read_text(encoding="utf-8") == "keep this report"



def test_report_cli_marks_corrupt_evidence_and_requires_human_review(tmp_path):
    database = tmp_path / "maziwa.db"
    destination = tmp_path / "corrupt-evidence-report.csv"
    evidence_root = _make_database(database)

    object_path = next((evidence_root / "sha256").glob("*/*/*"))
    object_path.write_bytes(b"tampered after ingestion")

    result = main([
        "--database", str(database),
        "--evidence-root", str(evidence_root),
        "--query", "rural access road",
        "--output", str(destination),
    ])

    with destination.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))

    assert result == 0
    assert len(rows) == 1
    assert rows[0]["evidence_integrity_status"] == "CORRUPT"
    assert rows[0]["human_review_required"] == "yes"
