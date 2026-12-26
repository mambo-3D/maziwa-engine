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
    )


def test_csv_report_includes_provenance_and_review_signal():
    output = io.StringIO()
    count = write_tender_report(
        [
            {
                "tender_ref": "TEST/ROAD/CSV-001",
                "title": "Repair of rural access road",
                "deadline_changed": 1,
                "source_sha256": "9" * 64,
                "acquisition_count": 2,
            }
        ],
        output,
    )

    rows = list(csv.DictReader(io.StringIO(output.getvalue())))

    assert count == 1
    assert rows[0]["tender_ref"] == "TEST/ROAD/CSV-001"
    assert rows[0]["deadline_changed"] == "1"
    assert rows[0]["human_review_required"] == "yes"
    assert rows[0]["source_sha256"] == "9" * 64
    assert rows[0]["acquisition_count"] == "2"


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
