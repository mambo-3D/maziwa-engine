"""
Maziwa Intelligence Engine
Excel Tender Reader

Purpose:
    Read tender records from an Excel workbook.
    Find possible road construction tenders.
    Never modify the original Excel file.
"""

# Import Path to handle file paths safely.
from pathlib import Path

# Import Any because spreadsheet cells can contain different data types.
from typing import Any

# Import openpyxl to read Excel workbooks.
from openpyxl import load_workbook


# These are the eight columns we expect in our spreadsheet.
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
    limit: int = 5,
) -> list[dict[str, Any]]:
    """
    Read up to five possible road-work tenders.

    A record qualifies when:
        1. Its procurement category is Works.
        2. Its title contains the word road.

    These are candidates, not verified road projects.
    """

    # Convert the supplied path into a Path object.
    workbook_path = Path(workbook_path)

    # Refuse to continue if the requested number is invalid.
    if limit < 1:
        raise ValueError("The record limit must be at least 1.")

    # Check that the Excel file actually exists.
    if not workbook_path.is_file():
        raise FileNotFoundError(workbook_path)

    # Open the preserved evidence as a binary file.
    # Binary streams allow openpyxl to read files without an .xlsx extension.
    source_stream = workbook_path.open("rb")

    # Start with no workbook in case opening fails.
    workbook = None

    try:
        # Read the preserved file, not the original Excel file.
        workbook = load_workbook(
            filename=source_stream,
            read_only=True,
            data_only=True,
        )
        # Select the first worksheet.
        worksheet = workbook.active

        # Read worksheet rows as ordinary Python values.
        rows = worksheet.iter_rows(values_only=True)

        # The first row contains the column names.
        header_row = next(rows, None)

        # Stop if the worksheet has no header row.
        if header_row is None:
            raise ValueError("The Excel worksheet is empty.")

        # Clean whitespace from each column name.
        headers = [
            str(value).strip() if value is not None else ""
            for value in header_row
        ]

        # Find any required columns missing from the spreadsheet.
        missing = [
            column
            for column in REQUIRED_COLUMNS
            if column not in headers
        ]

        # Stop rather than silently reading the wrong columns.
        if missing:
            raise ValueError(
                f"Missing Excel columns: {missing}"
            )

        # Remember the position of each required column.
        positions = {
            column: headers.index(column)
            for column in REQUIRED_COLUMNS
        }

        # This list will contain our matching tender records.
        candidates = []

        # Start at row 2 because row 1 contains the column headings.
        for source_row_number, row in enumerate(rows, start=2):

            # Ignore completely empty rows.
            if not row or not any(value is not None for value in row):
                continue

            # Convert the spreadsheet row into a dictionary.
            record = {
                column: (
                    row[index] if index < len(row) else None
                )
                for column, index in positions.items()
            }
            # Remember the original Excel row for traceability.
            record["source_row"] = source_row_number

            # Read the procurement category safely.
            category = str(
                record["Procurement Category"] or ""
            ).strip().casefold()

            # Read the tender title safely.
            title = str(
                record["title"] or ""
            ).strip().casefold()

            # Ignore records outside the Works category.
            if category != "works":
                continue

            # Ignore titles that do not contain the word road.
            if "road" not in title:
                continue

            # Keep the matching record.
            candidates.append(record)

            # Stop once we have enough records.
            if len(candidates) >= limit:
                break

        # Return the matching records to whoever called this function.
        return candidates

    finally:
        # Close the workbook if it was successfully opened.
        try:
            if workbook is not None:
                workbook.close()

        # Always close the underlying binary file.
        finally:
            source_stream.close()
