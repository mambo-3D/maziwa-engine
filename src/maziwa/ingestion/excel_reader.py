"""
Maziwa Intelligence Engine
Excel Tender Reader

Purpose:
    Read tender records from an Excel workbook.
    Find possible road-work tenders.
    Never modify the original Excel file.

These are candidates for human review, not verified road projects.
"""

from pathlib import Path
import re
from typing import Any

from openpyxl import load_workbook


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

    A record qualifies when:
        1. Its procurement category is Works.
        2. Its title contains 'road' or 'roads' as a whole word.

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

            title = str(record["title"] or "").strip()

            if category != "works":
                continue

            # Whole-word matching prevents 'broadband' matching 'road'.
            if re.search(r"\broads?\b", title, flags=re.IGNORECASE) is None:
                continue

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
