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
    "road_work_classification",
    "road_work_reason",
    "road_work_classification_basis",
    "road_work_review_required",
    "procuring_entity",
    "procurement_method",
    "procurement_category",
    "published_at",
    "close_at",
    "addendum_added",
    "tender_status",
    "previous_close_at",
    "chronology_basis",
    "chronology_status",
    "deadline_changed",
    "unresolved_deadline_conflict",
    "deadline_alert_event_key",
    "deadline_alert_pending",
    "deadline_alert_review_status",
    "deadline_alert_reviewer",
    "deadline_alert_reviewed_at_utc",
    "chronology_basis_confidence",
    "alert_previous_close_at",
    "alert_current_close_at",
    "human_review_required",
    "evidence_integrity_status",
    "supporting_evidence_count",
    "supporting_evidence_integrity_status",
    "supporting_evidence_json",
    "is_latest",
    "latest_status",
    "source_file",
    "source_url",
    "source_terms_url",
    "source_retrieved_at_utc",
    "source_published_at_utc",
    "source_row",
    "source_sha256",
    "source_size_bytes",
    "acquisition_count",
    "first_ingested_at_utc",
    "last_ingested_at_utc",
    "last_observed_at_utc",
    "opportunity_type",
    "opportunity_type_reason",
    "opportunity_type_basis",
    "opportunity_type_review_required",
    "geographic_region",
    "geographic_region_status",
    "geographic_region_basis",
    "geographic_region_reference_code",
    "geographic_region_review_required",
)


def _spreadsheet_safe(value):
    """Prefix formula-like text so spreadsheet software treats it as text."""
    if isinstance(value, str):
        first_character = value.lstrip(" \t\r\n")[:1]
        if first_character in {"=", "+", "-", "@"}:
            return "'" + value
    return value


def write_tender_report(results: list[dict], output: TextIO) -> int:
    """
    Write provenance-aware search results as CSV.

    The function accepts an already-open text stream so callers control
    whether output goes to stdout, a new file, or another destination.
    Formula-like text is escaped for spreadsheet safety.
    """
    writer = csv.DictWriter(
        output,
        fieldnames=REPORT_COLUMNS,
        extrasaction="ignore",
    )
    writer.writeheader()

    for result in results:
        row = {
            column: _spreadsheet_safe(result.get(column))
            for column in REPORT_COLUMNS
        }
        alert_pending = bool(result.get("deadline_alert_pending"))
        unresolved_conflict = bool(
            result.get("unresolved_deadline_conflict")
        )
        integrity_status = (
            result.get("evidence_integrity_status") or "NOT_CHECKED"
        )
        supporting_integrity_status = (
            result.get("supporting_evidence_integrity_status") or "NONE"
        )
        row["evidence_integrity_status"] = integrity_status
        row["supporting_evidence_count"] = int(
            result.get("supporting_evidence_count") or 0
        )
        row["supporting_evidence_integrity_status"] = supporting_integrity_status
        row["supporting_evidence_json"] = _spreadsheet_safe(
            result.get("supporting_evidence_json") or "[]"
        )
        row["road_work_review_required"] = (
            "yes" if result.get("road_work_review_required") else "no"
        )
        row["opportunity_type_review_required"] = (
            "yes" if result.get("opportunity_type_review_required") else "no"
        )
        row["geographic_region_review_required"] = (
            "yes" if result.get("geographic_region_review_required") else "no"
        )
        row["deadline_alert_pending"] = "yes" if alert_pending else "no"
        row["unresolved_deadline_conflict"] = (
            "yes" if unresolved_conflict else "no"
        )
        row["human_review_required"] = (
            "yes"
            if (
                alert_pending
                or result.get("deadline_changed")
                or unresolved_conflict
                or result.get("road_work_review_required")
                or result.get("opportunity_type_review_required")
                or result.get("geographic_region_review_required")
                or integrity_status != "VERIFIED"
                or result.get("human_review_required")
                or supporting_integrity_status not in {"NONE", "VERIFIED"}
            )
            else "no"
        )
        writer.writerow(row)

    return len(results)
