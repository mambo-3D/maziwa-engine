"""Tests for the read-only procurement CSV report command."""
import csv
import io

import pytest

from maziwa.ingestion.sqlite_store import save_sightings
from maziwa.reporting.csv_export import write_tender_report
from report_tenders import main


def _make_database(path):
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
        source_sha256="9" * 64,
        source_size_bytes=1024,
        acquisition_key="csv-report-fixture",
        source_url="https://example.invalid/notice.xlsx",
        source_retrieved_at_utc="2026-12-20T10:00:00+00:00",
        source_terms_url="https://example.invalid/terms",
    )


def test_csv_report_includes_provenance_and_review_signal():
    output = io.StringIO()
    count = write_tender_report(
        [{
            "tender_ref": "TEST/ROAD/CSV-001",
            "title": "Repair of rural access road",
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
    _make_database(database)
    database_before = database.read_bytes()
    result = main([
        "--database", str(database),
        "--query", "rural access road",
        "--output", str(destination),
    ])
    with destination.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    assert result == 0
    assert len(rows) == 1
    assert rows[0]["tender_ref"] == "TEST/ROAD/CSV-001"
    assert rows[0]["human_review_required"] == "no"
    assert database.read_bytes() == database_before


def test_report_cli_supports_open_tenders_and_provenance(tmp_path):
    database = tmp_path / "maziwa.db"
    destination = tmp_path / "open-tenders.csv"
    _make_database(database)
    database_before = database.read_bytes()
    result = main([
        "--database", str(database),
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
    _make_database(database)
    with pytest.raises(SystemExit):
        main(["--database", str(database), "--open-tenders"])


def test_report_cli_refuses_to_overwrite_existing_file(tmp_path):
    database = tmp_path / "maziwa.db"
    destination = tmp_path / "existing-report.csv"
    _make_database(database)
    destination.write_text("keep this report", encoding="utf-8")
    with pytest.raises(FileExistsError):
        main([
            "--database", str(database),
            "--output", str(destination),
        ])
    assert destination.read_text(encoding="utf-8") == "keep this report"
