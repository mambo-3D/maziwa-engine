"""
Maziwa Intelligence
First Tender Import

Excel -> Evidence -> SQLite -> Terminal
"""

# Import Path for file handling.
from pathlib import Path

# Import SQLite for checking saved records.
import sqlite3

# Import the existing evidence preservation system.
from maziwa.preservation.store import EvidenceStore

# Import our Excel reader.
from maziwa.ingestion.excel_reader import read_road_tender_candidates

# Import our new SQLite storage function.
from maziwa.ingestion.sqlite_store import save_candidates


# Locate the original Excel workbook.
source_file = Path("apiactive-tenders.xlsx")

# Locate the SQLite database.
database_file = Path("data/maziwa.db")

# Create the evidence storage machine.
evidence_store = EvidenceStore(Path("evidence"))

# Preserve the Excel workbook before extracting anything.
evidence = evidence_store.preserve(source_file)

# Reuse the fingerprint returned by the preservation system.
source_hash = evidence.sha256

# Display the evidence preservation result.
print(f"Evidence preserved: {evidence.storage_path}")
print(f"Already existed: {evidence.duplicate}")

# Verify the preserved file before extracting anything.
stored_hash = EvidenceStore.calculate_hash(
    evidence.storage_path
)

# Stop immediately if the preserved evidence has changed.
if stored_hash != evidence.sha256:
    raise RuntimeError(
        "Preserved evidence integrity check failed."
    )

# Extract information only after evidence verification succeeds.
records = read_road_tender_candidates(
    evidence.storage_path,
    limit=5,
)
# Save the extracted records into SQLite.
inserted, skipped = save_candidates(
    records=records,
    database_path=database_file,
    source_file=source_file.name,
    source_sha256=source_hash,
)

# Display the import results.
print("\n=== MAZIWA IMPORT REPORT ===")
print(f"New records: {inserted}")
print(f"Duplicates skipped: {skipped}")

# Connect to SQLite to verify what was saved.
connection = sqlite3.connect(database_file)

try:
    # Retrieve the stored tender records.
    saved_records = connection.execute(
        """
        SELECT tender_ref, title, procuring_entity,
               source_row, review_status
        FROM tender_candidates
        ORDER BY source_row
        """
    ).fetchall()

    # Display the actual database contents.
    print("\n=== DATABASE VERIFICATION ===")

    for record in saved_records:
        print(f"\nReference: {record[0]}")
        print(f"Title: {record[1]}")
        print(f"Organization: {record[2]}")
        print(f"Excel row: {record[3]}")
        print(f"Review status: {record[4]}")

finally:
    # Close the database connection.
    connection.close()
