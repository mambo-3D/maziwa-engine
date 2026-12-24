"""
Maziwa Intelligence Engine
Tender Database Storage

Purpose:
    Save extracted tender records into SQLite.

Rules:
    1. Never overwrite existing tender records.
    2. Use tender_ref to identify each tender.
    3. Keep the original Excel filename and SHA-256.
    4. Remember the original Excel row number.
    5. Mark imported candidates as unreviewed.
"""

# Import SQLite, which comes with Python.
import sqlite3

# Import date tools for timestamps and Excel dates.
from datetime import date, datetime, timezone

# Import Path for safe file handling.
from pathlib import Path


def convert_value(value):
    """Convert Excel values into SQLite-compatible values."""

    # Convert Python datetime objects into readable text.
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")

    # Convert date objects into readable text.
    if isinstance(value, date):
        return value.isoformat()

    # Convert True and False into SQLite integers.
    if isinstance(value, bool):
        return int(value)

    # Leave ordinary text, numbers and None unchanged.
    return value


def save_candidates(
    records: list[dict],
    database_path: Path,
    source_file: str,
    source_sha256: str,
) -> tuple[int, int]:
    """
    Save candidate tenders into SQLite.

    Returns:
        inserted: Number of new records saved.
        skipped: Number of duplicate tender references.
    """

    # Convert the database path into a Path object.
    database_path = Path(database_path)

    # Create the parent directory if it does not exist.
    database_path.parent.mkdir(parents=True, exist_ok=True)

    # Open the SQLite database.
    connection = sqlite3.connect(database_path)

    # Count new and duplicate records.
    inserted = 0
    skipped = 0

    try:
        # Create the table if this is the first run.
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tender_candidates (
                tender_ref TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                procuring_entity TEXT,
                procurement_method TEXT,
                procurement_category TEXT,
                published_at TEXT,
                close_at TEXT,
                addendum_added TEXT,
                source_file TEXT NOT NULL,
                source_sha256 TEXT NOT NULL,
                source_row INTEGER NOT NULL,
                source_url TEXT,
                ingested_at_utc TEXT NOT NULL,
                review_status TEXT NOT NULL
            )
            """
        )

        # Record when this import is happening.
        # This is an ingestion time, not the original download time.
        ingested_at = datetime.now(timezone.utc).isoformat()

        # Process every extracted tender.
        for record in records:

            # Make sure every record has a tender reference.
            tender_ref = record.get("tender_ref")

            if not tender_ref:
                raise ValueError("A tender is missing its reference.")

            # Prepare the values for SQLite.
            values = (
                str(tender_ref),
                convert_value(record.get("title")),
                convert_value(record.get("Pe")),
                convert_value(record.get("Procurement Method")),
                convert_value(record.get("Procurement Category")),
                convert_value(record.get("published_at")),
                convert_value(record.get("close_at")),
                convert_value(record.get("addendum_added")),
                source_file,
                source_sha256,
                record["source_row"],
                None,  # Original website URL is currently unknown.
                ingested_at,
                "unreviewed",
            )

            # Insert the tender unless its reference already exists.
            cursor = connection.execute(
                """
                INSERT INTO tender_candidates (
                    tender_ref,
                    title,
                    procuring_entity,
                    procurement_method,
                    procurement_category,
                    published_at,
                    close_at,
                    addendum_added,
                    source_file,
                    source_sha256,
                    source_row,
                    source_url,
                    ingested_at_utc,
                    review_status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tender_ref) DO NOTHING
                """,
                values,
            )

            # SQLite reports one changed row for a new insertion.
            if cursor.rowcount == 1:
                inserted += 1
            else:
                skipped += 1

        # Save all successful database changes.
        connection.commit()

    except Exception:
        # Undo incomplete changes if something goes wrong.
        connection.rollback()

        # Pass the error back to the caller.
        raise

    finally:
        # Always close the database connection.
        connection.close()

    # Return the number inserted and skipped.
    return inserted, skipped
