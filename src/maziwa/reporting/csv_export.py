"""
Maziwa Intelligence Engine
Procurement CSV Report Export

Exports read-only tender search results. CSV output is a report artifact;
it never modifies the evidence database.
"""

import csv
from typing import TextIO


REPORT_COLUMNS = (
    "tender_ref",
    "title",
    "procuring_entity",
    "procurement_method",
    "procurement_category",
    "published_at",
    "close_at",
    "previous_close_at",
    "deadline_changed",
    "human_review_required",
    "is_latest",
    "source_sha256",
    "source_size_bytes",
    "acquisition_count",
    "first_ingested_at_utc",
    "last_ingested_at_utc",
    "last_observed_at_utc",
)


def write_tender_report(results: list[dict], output: TextIO) -> int:
    """
    Write provenance-aware search results as CSV.

    The function accepts an already-open text stream so callers control
    whether output goes to stdout, a new file, or another destination.
    """
    writer = csv.DictWriter(
        output,
        fieldnames=REPORT_COLUMNS,
        extrasaction="ignore",
    )
    writer.writeheader()

    for result in results:
        row = {
            column: result.get(column)
            for column in REPORT_COLUMNS
        }
        row["human_review_required"] = (
            "yes" if result.get("deadline_changed") else "no"
        )
        writer.writerow(row)

    return len(results)
