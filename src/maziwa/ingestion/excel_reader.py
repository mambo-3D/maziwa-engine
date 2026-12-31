"""
Maziwa Intelligence Engine
Excel Tender Reader

Purpose:
    Read tender records from an Excel workbook.
    Find road works, related infrastructure, and road-network operations.
    Never modify the original Excel file.

Classifications are screening signals, not verified road projects.
"""

from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from maziwa.ingestion.road_classifier import classify_road_work
from maziwa.ingestion.opportunity_type import classify_opportunity_type


REQUIRED_COLUMNS = (
    "tender_ref",
    "title",
    "Pe",
    "Procurement Method",
    "Procurement Category",
    "close_at",
    "published_at",
    "addendum_added",
)


def read_road_tender_candidates(
    workbook_path: Path,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """
    Read possible road-work tenders from a preserved workbook.

    Only records in the Works category are considered. Road-work candidates
    are retained using the existing title classifier. Explicit road-network
    operations are retained separately even when they are NOT_ROAD_WORK, so
    operational procurement is not mislabeled as physical road construction.
    Incidental road-location references remain excluded.

    By default, scan the complete worksheet. Pass a positive limit only
    when a caller deliberately wants to cap the number of candidates.
    """

    workbook_path = Path(workbook_path)

    if limit is not None and (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit < 1
    ):
        raise ValueError("The record limit must be a positive integer or None.")

    if not workbook_path.is_file():
        raise FileNotFoundError(workbook_path)

    source_stream = workbook_path.open("rb")
    workbook = None

    try:
        workbook = load_workbook(
            filename=source_stream,
            read_only=True,
            data_only=True,
        )
        worksheet = workbook.active
        rows = worksheet.iter_rows(values_only=True)
        header_row = next(rows, None)

        if header_row is None:
            raise ValueError("The Excel worksheet is empty.")

        headers = [
            str(value).strip() if value is not None else ""
            for value in header_row
        ]

        missing = [
            column for column in REQUIRED_COLUMNS
            if column not in headers
        ]

        if missing:
            raise ValueError(f"Missing Excel columns: {missing}")

        positions = {
            column: headers.index(column)
            for column in REQUIRED_COLUMNS
        }

        candidates = []

        for source_row_number, row in enumerate(rows, start=2):
            if not row or not any(value is not None for value in row):
                continue

            record = {
                column: row[index] if index < len(row) else None
                for column, index in positions.items()
            }
            record["source_row"] = source_row_number

            category = str(
                record["Procurement Category"] or ""
            ).strip().casefold()

            if category != "works":
                continue

            assessment = classify_road_work(record["title"])
            opportunity = classify_opportunity_type(
                record["title"],
                road_assessment=assessment,
            )
            if not assessment.is_candidate and not opportunity.is_candidate:
                continue

            # Keep the road-work label truthful. Network operations can be a
            # relevant road-sector opportunity without being physical road work.
            record["road_work_classification"] = assessment.category.value
            record["road_work_reason"] = assessment.reason
            record["opportunity_type"] = opportunity.category.value
            record["opportunity_type_reason"] = opportunity.reason
            record["opportunity_type_basis"] = "TITLE_RULES"
            record["opportunity_type_review_required"] = opportunity.review_required
            candidates.append(record)

            if limit is not None and len(candidates) >= limit:
                break

        return candidates

    finally:
        try:
            if workbook is not None:
                workbook.close()
        finally:
            source_stream.close()
