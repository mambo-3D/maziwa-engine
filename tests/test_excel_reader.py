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


def test_reader_scans_all_road_candidates_and_excludes_broadband(tmp_path):
    """The default must not truncate at five or match 'road' inside broadband."""

    source = tmp_path / "many-candidates.xlsx"
    workbook = Workbook()
    worksheet = workbook.active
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

    for number in range(1, 8):
        worksheet.append([
            f"TEST/ROAD/{number:03d}",
            f"Construction of access road section {number}",
            "Example County",
            "Open Tender",
            "Works",
            "2027-02-01",
            "2026-12-20",
            "No",
        ])

    worksheet.append([
        "TEST/ICT/008",
        "Supply of broadband connectivity equipment",
        "Example County",
        "Open Tender",
        "Works",
        "2027-02-01",
        "2026-12-20",
        "No",
    ])
    workbook.save(source)
    workbook.close()

    evidence = EvidenceStore(tmp_path / "evidence").preserve(source)

    records = read_road_tender_candidates(evidence.storage_path)

    assert len(records) == 7
    assert [record["tender_ref"] for record in records] == [
        f"TEST/ROAD/{number:03d}" for number in range(1, 8)
    ]
    assert all("broadband" not in record["title"].casefold() for record in records)


def test_reader_respects_an_explicit_candidate_limit(tmp_path):
    """A caller may still request a deliberate result cap."""

    source = tmp_path / "limited-candidates.xlsx"
    workbook = Workbook()
    worksheet = workbook.active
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

    for number in range(1, 4):
        worksheet.append([
            f"TEST/ROAD/{number:03d}",
            f"Repair of road section {number}",
            "Example County",
            "Open Tender",
            "Works",
            "2027-02-01",
            "2026-12-20",
            "No",
        ])

    workbook.save(source)
    workbook.close()

    evidence = EvidenceStore(tmp_path / "evidence").preserve(source)
    records = read_road_tender_candidates(evidence.storage_path, limit=2)

    assert len(records) == 2



def test_reader_classifies_road_related_works_and_excludes_incidental_locations(tmp_path):
    source = tmp_path / "classified-candidates.xlsx"
    workbook = Workbook()
    worksheet = workbook.active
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

    rows = [
        ("TEST/ROAD/010", "Grading and graveling of Example Access Road", "Works"),
        ("TEST/BRIDGE/011", "Construction of a bridge over Example River", "Works"),
        ("TEST/SIGNS/012", "Supply of road safety signs", "Works"),
        ("TEST/ROAD/015", "UPGRADING TO BITUMEN STANDARD OF TETU ROAD", "Works"),
        ("TEST/SCHOOL/013", "Construction of classroom near main road", "Works"),
        ("TEST/GOODS/014", "Construction of access road", "Goods"),
    ]
    for tender_ref, title, category in rows:
        worksheet.append([
            tender_ref,
            title,
            "Example County",
            "Open Tender",
            category,
            "2027-02-01",
            "2026-12-20",
            "No",
        ])

    workbook.save(source)
    workbook.close()

    evidence = EvidenceStore(tmp_path / "evidence").preserve(source)
    records = read_road_tender_candidates(evidence.storage_path)

    assert [record["tender_ref"] for record in records] == [
        "TEST/ROAD/010",
        "TEST/BRIDGE/011",
        "TEST/SIGNS/012",
        "TEST/ROAD/015",
    ]
    assert [record["road_work_classification"] for record in records] == [
        "DIRECT_ROAD_WORK",
        "RELATED_INFRASTRUCTURE",
        "POSSIBLE_MATCH",
        "POSSIBLE_MATCH",
    ]
    assert records[-1]["opportunity_type"] == "POSSIBLE_ROAD_RELEVANCE"
    assert all(record["road_work_reason"] for record in records)
