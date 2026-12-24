"""
Tests for Maziwa's Excel extraction system.

We test that:
1. Excel files can be read from preserved evidence.
2. The original Excel file remains untouched.
3. The correct tender and Excel row are returned.
"""

# Import datetime to create realistic Excel dates.
from datetime import datetime

# Import Path for file handling.
from pathlib import Path

# Import openpyxl to generate a temporary test workbook.
from openpyxl import Workbook

# Import the Excel reader we want to test.
from maziwa.ingestion.excel_reader import read_road_tender_candidates

# Import our existing evidence preservation system.
from maziwa.preservation.store import EvidenceStore


def test_reader_extracts_from_preserved_evidence(tmp_path):
    """The Excel reader must work with an extensionless evidence file."""

    # Create a temporary original Excel file.
    source = tmp_path / "source.xlsx"

    # Create a new Excel workbook.
    workbook = Workbook()

    # Select the first worksheet.
    worksheet = workbook.active

    # Add the exact column headings expected by Maziwa.
    worksheet.append([
        "tender_ref",
        "title",
        "Pe",
        "Procurement Method",
        "Procurement Category",
        "close_at",
        "published_at",
        "addendum_added",
    ])

    # Add one realistic fictional road tender.
    worksheet.append([
        "TEST/ROAD/001",
        "Grading and graveling of Example Access Road",
        "Example County Government",
        "Open Tender",
        "Works",
        datetime(2027, 1, 15, 10, 0),
        datetime(2026, 12, 20),
        "No",
    ])

    # Save the temporary workbook.
    workbook.save(source)

    # Close the workbook to release its resources.
    workbook.close()

    # Create an evidence storage directory.
    store = EvidenceStore(tmp_path / "evidence")

    # Preserve the original workbook.
    evidence = store.preserve(source)

    # Confirm the evidence filename has no Excel extension.
    assert evidence.storage_path.suffix == ""

    # Confirm the original and preserved files have identical hashes.
    assert store.calculate_hash(source) == evidence.sha256
    assert store.calculate_hash(evidence.storage_path) == evidence.sha256

    # Read the tender from the preserved evidence copy.
    records = read_road_tender_candidates(
        evidence.storage_path,
        limit=5,
    )

    # Exactly one matching tender should be returned.
    assert len(records) == 1

    # Confirm the tender reference was extracted correctly.
    assert records[0]["tender_ref"] == "TEST/ROAD/001"

    # Confirm the original Excel row was recorded.
    assert records[0]["source_row"] == 2

    # Confirm the title was extracted correctly.
    assert records[0]["title"] == (
        "Grading and graveling of Example Access Road"
    )
