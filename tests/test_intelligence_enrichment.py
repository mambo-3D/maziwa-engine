"""Tests for conservative geography and opportunity-type enrichment."""

import csv
from pathlib import Path

from openpyxl import Workbook

from maziwa.geography.kura_region import KuraRegion, resolve_kura_region
from maziwa.ingestion.excel_reader import read_road_tender_candidates
from maziwa.ingestion.opportunity_type import (
    OpportunityType,
    classify_opportunity_type,
)
from maziwa.ingestion.road_classifier import (
    RoadWorkCategory,
    classify_road_work,
)
from maziwa.pipeline import ingest_excel_workbook
from maziwa.reporting.csv_export import write_tender_report
from maziwa.reporting.search import search_tenders


def test_kura_region_uses_only_supported_codes_in_exact_namespace():
    coast = resolve_kura_region("KURA/RMLF/COR/197/2026-2027")
    nairobi = resolve_kura_region("kura / rmlf / nrb / 021 / 2026-2027")

    assert coast.region is KuraRegion.COAST
    assert coast.status == "RESOLVED"
    assert coast.basis == "KURA_RMLF_REFERENCE_CODE"
    assert coast.review_required is False

    assert nairobi.region is KuraRegion.NAIROBI
    assert nairobi.reference_code == "NRB"

    unsupported = resolve_kura_region("KURA/RMLF/XYZ/001/2026-2027")
    assert unsupported.region is None
    assert unsupported.status == "UNSUPPORTED_CODE"
    assert unsupported.review_required is True

    unrelated = resolve_kura_region("OTHER/RMLF/COR/001/2026-2027")
    assert unrelated.region is None
    assert unrelated.status == "NOT_APPLICABLE"
    assert unrelated.review_required is False


def test_road_network_operations_do_not_become_road_works():
    title = "Package 35 Corridor Protection & Axel Load Control"

    road_assessment = classify_road_work(title)
    opportunity = classify_opportunity_type(
        title,
        road_assessment=road_assessment,
    )

    assert road_assessment.category is RoadWorkCategory.NOT_ROAD_WORK
    assert opportunity.category is OpportunityType.ROAD_NETWORK_OPERATIONS
    assert opportunity.is_candidate is True
    assert opportunity.review_required is True
    assert classify_opportunity_type(
        "Axle load control operations"
    ).category is OpportunityType.ROAD_NETWORK_OPERATIONS


def test_opportunity_taxonomy_reuses_existing_road_classifier():
    assert classify_opportunity_type(
        "Periodic maintenance of access roads"
    ).category is OpportunityType.ROAD_WORKS

    assert classify_opportunity_type(
        "Construction of a bridge over Example River"
    ).category is OpportunityType.RELATED_INFRASTRUCTURE

    assert classify_opportunity_type(
        "Supply of road safety signs"
    ).category is OpportunityType.POSSIBLE_ROAD_RELEVANCE

    assert classify_opportunity_type(
        "Supply of office chairs"
    ).category is OpportunityType.OTHER


def _write_source_workbook(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append([
        "tender_ref",
        "title",
        "Pe",
        "Procurement Method",
        "Procurement Category",
        "close_at",
        "published_at",
        "addendum_added",
    ])
    sheet.append([
        "KURA/RMLF/COR/197/2026-2027",
        "Package 35 Corridor Protection & Axel Load Control",
        "Kenya Urban Roads Authority",
        "Open Tender",
        "Works",
        "2027-01-14 10:00:00",
        "2026-12-23",
        1,
    ])
    sheet.append([
        "KURA/RMLF/NRB/021/2026-2027",
        "Periodic Maintenance of Old Mombasa Road",
        "Kenya Urban Roads Authority",
        "Open Tender",
        "Works",
        "2027-01-14 10:00:00",
        "2026-12-23",
        1,
    ])
    sheet.append([
        "TEST/OTHER/001",
        "Construction of classroom near main road",
        "Example County Government",
        "Open Tender",
        "Works",
        "2027-01-20 10:00:00",
        "2026-12-23",
        0,
    ])
    workbook.save(path)
    workbook.close()


def test_extractor_retains_explicit_network_operations_and_preserves_road_label(
    tmp_path,
):
    source = tmp_path / "kura-fixture.xlsx"
    _write_source_workbook(source)

    records = read_road_tender_candidates(source)

    assert [record["tender_ref"] for record in records] == [
        "KURA/RMLF/COR/197/2026-2027",
        "KURA/RMLF/NRB/021/2026-2027",
    ]
    operations = records[0]
    assert operations["road_work_classification"] == "NOT_ROAD_WORK"
    assert operations["opportunity_type"] == "ROAD_NETWORK_OPERATIONS"
    assert operations["opportunity_type_review_required"] is True


def test_pipeline_and_csv_report_expose_enrichment_and_addendum_flag(tmp_path):
    source = tmp_path / "kura-fixture.xlsx"
    evidence_root = tmp_path / "evidence"
    database = tmp_path / "maziwa-v5.db"
    _write_source_workbook(source)

    imported = ingest_excel_workbook(
        source,
        evidence_root=evidence_root,
        database_path=database,
        acquisition_key="kura-geography-test-001",
        source_retrieved_at_utc="2026-12-31T12:00:00+03:00",
    )

    assert imported.candidates_found == 2
    results = search_tenders(database, evidence_root=evidence_root, limit=20)
    by_reference = {row["tender_ref"]: row for row in results}

    operations = by_reference["KURA/RMLF/COR/197/2026-2027"]
    assert operations["road_work_classification"] == "NOT_ROAD_WORK"
    assert operations["opportunity_type"] == "ROAD_NETWORK_OPERATIONS"
    assert operations["opportunity_type_review_required"] is True
    assert operations["geographic_region"] == "COAST"
    assert operations["geographic_region_status"] == "RESOLVED"
    assert operations["geographic_region_review_required"] is False
    assert operations["human_review_required"] is True
    assert str(operations["addendum_added"]) == "1"

    old_mombasa_road = by_reference["KURA/RMLF/NRB/021/2026-2027"]
    assert old_mombasa_road["geographic_region"] == "NAIROBI"
    assert old_mombasa_road["geographic_region_reference_code"] == "NRB"

    report = tmp_path / "report.csv"
    with report.open("w", encoding="utf-8", newline="") as output:
        count = write_tender_report(results, output)

    assert count == 2
    with report.open(encoding="utf-8", newline="") as source_file:
        rows = {
            row["tender_ref"]: row
            for row in csv.DictReader(source_file)
        }

    exported = rows["KURA/RMLF/COR/197/2026-2027"]
    assert exported["addendum_added"] == "1"
    assert exported["opportunity_type"] == "ROAD_NETWORK_OPERATIONS"
    assert exported["opportunity_type_review_required"] == "yes"
    assert exported["geographic_region"] == "COAST"
    assert exported["geographic_region_basis"] == "KURA_RMLF_REFERENCE_CODE"
    assert exported["human_review_required"] == "yes"
