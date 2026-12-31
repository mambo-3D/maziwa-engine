"""
Reconcile multiple road-classifier review CSVs without split leakage.

The tool preserves original inputs, applies holdout precedence across
source-group and exact-title links, and records every resolution in an audit.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any

from maziwa.evaluation.road_classifier import LABELS, VALID_LABEL_BASES
from maziwa.evaluation.title_normalization import normalize_title_for_split_link
from maziwa.reporting.csv_export import _spreadsheet_safe


REVIEW_COLUMNS = (
    "record_id",
    "title",
    "gold_label",
    "split",
    "cohort",
    "source_group",
    "procuring_entity",
    "source_reference",
    "label_basis",
    "reviewer",
    "reviewed_at_utc",
    "review_status",
    "notes",
)

REQUIRED_COLUMNS = set(REVIEW_COLUMNS)
VALID_SPLITS = {"development", "holdout"}
VALID_COHORTS = {"REPRESENTATIVE", "CHALLENGE"}
VALID_REVIEW_STATUSES = {"PENDING", "REVIEWED", "ADJUDICATED"}
ANNOTATION_FIELDS = (
    "gold_label",
    "label_basis",
    "reviewer",
    "reviewed_at_utc",
    "review_status",
    "notes",
)
SPREADSHEET_TEXT_FIELDS = tuple(
    column for column in REVIEW_COLUMNS
    if column not in {"record_id", "split", "cohort", "review_status"}
)


def _normalise_title(value: str) -> str:
    """Normalize case and whitespace while preserving punctuation and words."""
    return " ".join(value.casefold().split())


def _normalise_entity(value: str) -> str:
    return " ".join(value.casefold().split())


def _canonical_timestamp(value: str, record_id: str) -> str:
    """Convert an ISO timestamp to UTC so equivalent offsets compare equally."""
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"Record {record_id!r} has an invalid reviewed_at_utc timestamp."
        ) from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(
            f"Record {record_id!r} reviewed_at_utc must include a timezone."
        )
    return parsed.astimezone(timezone.utc).isoformat()


def _annotation_signature(row: dict[str, str]) -> tuple[str, ...]:
    """Compare annotations semantically, including timezone-equivalent times."""
    timestamp = row["reviewed_at_utc"].strip()
    canonical = (
        _canonical_timestamp(timestamp, row["record_id"])
        if timestamp else ""
    )
    return (
        row["gold_label"].strip().upper(),
        row["label_basis"].strip().upper(),
        row["reviewer"].strip(),
        canonical,
        row["review_status"].strip().upper(),
        row["notes"].strip(),
    )


def _validate_csv_quotes(line: str, path: Path, line_number: int) -> None:
    """Reject malformed quoting and quoted fields spanning physical lines."""
    in_quotes = False
    after_quote = False
    at_field_start = True
    index = 0

    while index < len(line):
        character = line[index]

        if in_quotes:
            if character == '"':
                if index + 1 < len(line) and line[index + 1] == '"':
                    index += 2
                    continue
                in_quotes = False
                after_quote = True
        elif after_quote:
            if character != ",":
                raise ValueError(
                    f"{path}: line {line_number} has characters after a "
                    "closing CSV quote."
                )
            after_quote = False
            at_field_start = True
        elif character == ",":
            at_field_start = True
        elif character == '"':
            if not at_field_start:
                raise ValueError(
                    f"{path}: line {line_number} contains a quote inside "
                    "an unquoted CSV field."
                )
            in_quotes = True
            at_field_start = False
        else:
            at_field_start = False

        index += 1

    if in_quotes:
        raise ValueError(
            f"{path}: line {line_number} contains an unclosed quoted field "
            "or a line break inside a field."
        )


def _read_input(path: Path) -> tuple[list[dict[str, str]], dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(path)

    source_bytes = path.read_bytes()
    source_hash = sha256(source_bytes).hexdigest()
    rows: list[dict[str, str]] = []

    try:
        decoded = source_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"{path}: input CSV is not valid UTF-8.") from error
    physical_lines = io.StringIO(decoded, newline="").readlines()

    if not physical_lines:
        raise ValueError(f"Input CSV is empty or has no header: {path}")

    try:
        header_line = physical_lines[0].rstrip("\r\n")
        _validate_csv_quotes(header_line, path, 1)
        headers = next(csv.reader([header_line], strict=True))
    except csv.Error as error:
        raise ValueError(f"{path}: malformed CSV header: {error}") from error

    headers = [header.strip() for header in headers]
    if not headers or any(not header for header in headers):
        raise ValueError(f"{path}: CSV header contains an empty column name.")
    if len(headers) != len(set(headers)):
        duplicates = sorted({
            header for header in headers if headers.count(header) > 1
        })
        raise ValueError(f"{path}: duplicate CSV headers: {duplicates}")

    missing = sorted(REQUIRED_COLUMNS - set(headers))
    unexpected = sorted(set(headers) - REQUIRED_COLUMNS)
    if missing:
        raise ValueError(
            f"Input CSV {path} is missing required columns: {missing}"
        )
    if unexpected:
        raise ValueError(
            f"Input CSV {path} has unexpected columns: {unexpected}. "
            "Add them to the review schema explicitly instead of dropping them."
        )

    for line_number, physical_line in enumerate(physical_lines[1:], start=2):
        line = physical_line.rstrip("\r\n")
        _validate_csv_quotes(line, path, line_number)
        try:
            values = next(csv.reader([line], strict=True))
        except csv.Error as error:
            raise ValueError(
                f"{path}: malformed CSV at line {line_number}: {error}"
            ) from error

        if len(values) != len(headers):
            raise ValueError(
                f"{path}: line {line_number} has {len(values)} cells; "
                f"expected {len(headers)}. Extra or missing cells are not allowed."
            )
        if any("\r" in value or "\n" in value for value in values):
            raise ValueError(
                f"{path}: line {line_number} contains a line break inside a field."
            )

        raw = dict(zip(headers, values))
        row = {column: raw[column] for column in REVIEW_COLUMNS}

        record_id = row["record_id"].strip()
        title = row["title"].strip()
        split = row["split"].strip().casefold()
        cohort = row["cohort"].strip().upper()
        source_group = row["source_group"].strip()
        procuring_entity = row["procuring_entity"].strip()
        source_reference = row["source_reference"].strip()
        status = row["review_status"].strip().upper()

        if not record_id:
            raise ValueError(f"{path}: line {line_number} has an empty record_id.")
        if not title:
            raise ValueError(f"{path}: line {line_number} has an empty title.")
        if not source_group:
            raise ValueError(
                f"{path}: line {line_number} has an empty source_group."
            )
        if not source_reference:
            raise ValueError(
                f"{path}: line {line_number} has an empty source_reference."
            )
        if split not in VALID_SPLITS:
            raise ValueError(
                f"{path}: line {line_number} has invalid split {split!r}."
            )
        if cohort not in VALID_COHORTS:
            raise ValueError(
                f"{path}: line {line_number} has invalid cohort {cohort!r}."
            )
        if status not in VALID_REVIEW_STATUSES:
            raise ValueError(
                f"{path}: line {line_number} has invalid review_status {status!r}."
            )

        gold_label = row["gold_label"].strip().upper()
        label_basis = row["label_basis"].strip().upper()
        reviewer = row["reviewer"].strip()
        reviewed_at = row["reviewed_at_utc"].strip()
        notes = row["notes"].strip()

        if status == "PENDING":
            if gold_label or label_basis or reviewer or reviewed_at:
                raise ValueError(
                    f"{path}: line {line_number} is PENDING but contains "
                    "review metadata. Complete the review or clear those fields."
                )
        else:
            if gold_label not in LABELS:
                raise ValueError(
                    f"{path}: line {line_number} has invalid gold_label "
                    f"{gold_label!r}."
                )
            if label_basis not in VALID_LABEL_BASES:
                raise ValueError(
                    f"{path}: line {line_number} has invalid label_basis "
                    f"{label_basis!r}."
                )
            if not reviewer:
                raise ValueError(f"{path}: line {line_number} has no reviewer.")
            _canonical_timestamp(reviewed_at, record_id)

        row["record_id"] = record_id
        row["title"] = title
        row["split"] = split
        row["cohort"] = cohort
        row["source_group"] = source_group
        row["procuring_entity"] = procuring_entity
        row["source_reference"] = source_reference
        row["review_status"] = status
        row["gold_label"] = gold_label
        row["label_basis"] = label_basis
        row["reviewer"] = reviewer
        row["reviewed_at_utc"] = reviewed_at
        row["notes"] = notes
        rows.append(row)

    return rows, {
        "file": path.name,
        "sha256": source_hash,
        "records": len(rows),
        "unique_source_groups": len({row["source_group"] for row in rows}),
    }


def _title_components(
    group_titles: dict[str, set[str]],
) -> dict[str, set[str]]:
    """Connect groups sharing an exact normalized title using union-find."""
    parents = {group: group for group in group_titles}

    def find(group: str) -> str:
        while parents[group] != group:
            parents[group] = parents[parents[group]]
            group = parents[group]
        return group

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            # Stable root choice makes component IDs independent of input order.
            lower, higher = sorted((left_root, right_root))
            parents[higher] = lower

    title_groups: dict[str, list[str]] = {}
    for group, titles in group_titles.items():
        for title in titles:
            title_groups.setdefault(title, []).append(group)

    for groups in title_groups.values():
        ordered = sorted(set(groups))
        for group in ordered[1:]:
            union(ordered[0], group)

    components: dict[str, set[str]] = {}
    for group in sorted(group_titles):
        components.setdefault(find(group), set()).add(group)
    return components


def reconcile_review_csvs(
    input_paths: list[Path],
    output_dir: Path,
) -> dict[str, Any]:
    """
    Reconcile review CSVs and publish all artifacts through one directory rename.

    The staging directory is created beside the destination so the rename uses
    the same filesystem. The destination directory must not already exist.
    """
    paths = [Path(path) for path in input_paths]
    output_dir = Path(output_dir)
    if len(paths) < 2:
        raise ValueError("At least two input CSV files are required.")

    resolved_inputs = [path.resolve() for path in paths]
    if len(set(resolved_inputs)) != len(resolved_inputs):
        raise ValueError("The same input file was supplied more than once.")
    if any(not path.is_file() for path in paths):
        missing = [str(path) for path in paths if not path.is_file()]
        raise FileNotFoundError(", ".join(missing))
    if output_dir.exists():
        raise FileExistsError(output_dir)

    output_dir.parent.mkdir(parents=True, exist_ok=True)

    all_entries: list[dict[str, Any]] = []
    input_summaries: list[dict[str, Any]] = []
    seen_record_ids: set[str] = set()

    for path in paths:
        rows, input_summary = _read_input(path)
        input_summaries.append(input_summary)
        for row in rows:
            if row["record_id"] in seen_record_ids:
                raise ValueError(
                    f"Duplicate record_id across inputs: {row['record_id']!r}"
                )
            seen_record_ids.add(row["record_id"])
            all_entries.append({
                "row": row,
                "input_file": path.name,
                "input_sha256": input_summary["sha256"],
            })

    groups: dict[str, list[dict[str, Any]]] = {}
    observations: dict[tuple[str, str], list[dict[str, Any]]] = {}
    group_titles: dict[str, set[str]] = {}
    group_entities: dict[str, set[str]] = {}

    for entry in all_entries:
        row = entry["row"]
        group = row["source_group"]
        normalized_title = _normalise_title(row["title"])
        split_title_key = normalize_title_for_split_link(row["title"])
        if not split_title_key:
            raise ValueError(
                f"Record {row['record_id']!r} has no searchable title characters."
            )
        groups.setdefault(group, []).append(entry)
        # Observation identity retains punctuation; this key only links splits.
        observations.setdefault((group, normalized_title), []).append(entry)
        group_titles.setdefault(group, set()).add(split_title_key)
        group_entities.setdefault(group, set()).add(
            _normalise_entity(row["procuring_entity"])
        )

    group_source_splits: dict[str, list[str]] = {}
    group_cohorts: dict[str, str] = {}
    group_entity_display: dict[str, str] = {}

    for group, entries in sorted(groups.items()):
        splits = sorted({entry["row"]["split"] for entry in entries})
        cohorts = sorted({entry["row"]["cohort"] for entry in entries})
        entities = group_entities[group]
        if len(cohorts) != 1:
            raise ValueError(
                f"Source group {group!r} crosses cohort boundaries: {cohorts}. "
                "Resolve the cohort conflict manually; no cohort is preferred."
            )
        if len(entities) != 1:
            raise ValueError(
                f"Source group {group!r} contains multiple procuring entities: "
                f"{sorted(entities)}. The source_group identity is unsafe."
            )
        group_source_splits[group] = splits
        group_cohorts[group] = cohorts[0]
        group_entity_display[group] = min(
            entry["row"]["procuring_entity"] for entry in entries
        )

    components = _title_components(group_titles)
    group_component: dict[str, str] = {}
    component_audit: dict[str, dict[str, Any]] = {}
    group_final_splits: dict[str, str] = {}

    for root, component_groups in sorted(components.items()):
        source_splits = sorted({
            split
            for group in component_groups
            for split in group_source_splits[group]
        })
        final_split = "holdout" if "holdout" in source_splits else "development"
        component_titles = sorted({
            title
            for group in component_groups
            for title in group_titles[group]
        })
        component_id = sha256(
            "\x1f".join(sorted(component_groups)).encode("utf-8")
        ).hexdigest()[:20]

        component_audit[component_id] = {
            "source_groups": sorted(component_groups),
            "normalized_titles": component_titles,
            "source_splits": source_splits,
            "final_split": final_split,
            "group_count": len(component_groups),
        }
        for group in component_groups:
            group_component[group] = component_id
            group_final_splits[group] = final_split

    # Never move a reviewed development record into holdout. The row may already
    # have influenced rule design, so relabelling its split cannot restore it.
    reviewed_rows_moved = [
        entry["row"]["record_id"]
        for entry in all_entries
        if (
            entry["row"]["split"] == "development"
            and group_final_splits[entry["row"]["source_group"]] == "holdout"
            and entry["row"]["review_status"] != "PENDING"
        )
    ]
    if reviewed_rows_moved:
        raise ValueError(
            "Reviewed development records would be reassigned to holdout: "
            f"{sorted(reviewed_rows_moved)}. Keep them in development or collect "
            "a new untouched holdout; reconciliation will not relabel them."
        )

    group_assignments: dict[str, dict[str, Any]] = {}
    for group in sorted(groups):
        component_id = group_component[group]
        group_assignments[group] = {
            "source_splits": group_source_splits[group],
            "final_split": group_final_splits[group],
            "cohort": group_cohorts[group],
            "procuring_entity": group_entity_display[group],
            "normalized_titles": sorted(group_titles[group]),
            "title_component_id": component_id,
            "title_linked_groups": component_audit[component_id]["source_groups"],
            "source_rows": len(groups[group]),
            "observation_count": sum(
                observation_group == group
                for observation_group, _ in observations
            ),
        }

    reconciled_rows: list[dict[str, str]] = []
    observation_audit: list[dict[str, Any]] = []
    duplicate_observation_count = 0

    for (group, normalized_title), entries in sorted(observations.items()):
        signatures = {
            _annotation_signature(entry["row"])
            for entry in entries
        }
        if len(signatures) != 1:
            record_ids = sorted(entry["row"]["record_id"] for entry in entries)
            raise ValueError(
                "Duplicate observation has conflicting review annotations: "
                f"source_group={group!r}, record_ids={record_ids}. "
                "Adjudicate the annotations before reconciliation."
            )

        ordered = sorted(
            entries,
            key=lambda entry: (
                entry["row"]["source_reference"].casefold(),
                entry["row"]["record_id"],
                entry["input_sha256"],
            ),
        )
        canonical = ordered[0]
        final_split = group_final_splits[group]
        output_row = dict(canonical["row"])
        output_row["split"] = final_split
        reconciled_rows.append(output_row)

        duplicate_count = len(entries) - 1
        duplicate_observation_count += duplicate_count
        observation_audit.append({
            "canonical_record_id": output_row["record_id"],
            "source_group": group,
            "normalized_title": normalized_title,
            "title": output_row["title"],
            "procuring_entity": output_row["procuring_entity"],
            "final_split": final_split,
            "cohort": output_row["cohort"],
            "review_annotations": {
                field: output_row[field] for field in ANNOTATION_FIELDS
            },
            "duplicate_copies_collapsed": duplicate_count,
            "source_records": [
                {
                    "input_file": entry["input_file"],
                    "input_sha256": entry["input_sha256"],
                    "record_id": entry["row"]["record_id"],
                    "source_reference": entry["row"]["source_reference"],
                    "original_split": entry["row"]["split"],
                    "final_split": final_split,
                    "canonical": entry is canonical,
                    "source_title": entry["row"]["title"],
                    "source_procuring_entity": entry["row"]["procuring_entity"],
                    "review_annotations": {
                        field: entry["row"][field]
                        for field in ANNOTATION_FIELDS
                    },
                }
                for entry in ordered
            ],
        })

    reconciled_rows.sort(
        key=lambda row: (
            row["source_group"],
            _normalise_title(row["title"]),
            row["record_id"],
        )
    )

    conflicting_groups = [
        group for group, splits in group_source_splits.items()
        if len(splits) > 1
    ]
    conflicting_title_components = [
        component_id
        for component_id, item in component_audit.items()
        if len(item["source_splits"]) > 1
    ]
    title_linked_groups = sum(
        len(item["source_groups"])
        for item in component_audit.values()
        if len(item["source_groups"]) > 1
    )
    groups_remapped_to_holdout = sum(
        "holdout" not in group_source_splits[group]
        and group_final_splits[group] == "holdout"
        for group in groups
    )
    rows_remapped_to_holdout = sum(
        entry["row"]["split"] == "development"
        and group_final_splits[entry["row"]["source_group"]] == "holdout"
        for entry in all_entries
    )

    group_counts = {
        split: sum(value == split for value in group_final_splits.values())
        for split in sorted(VALID_SPLITS)
    }
    observation_counts = {
        split: sum(row["split"] == split for row in reconciled_rows)
        for split in sorted(VALID_SPLITS)
    }
    pending_observations = sum(
        row["review_status"] == "PENDING" for row in reconciled_rows
    )

    input_summaries.sort(key=lambda item: (item["sha256"], item["file"].casefold()))

    csv_stream = io.StringIO(newline="")
    writer = csv.DictWriter(csv_stream, fieldnames=REVIEW_COLUMNS)
    writer.writeheader()
    for row in reconciled_rows:
        writer.writerow({
            column: (
                _spreadsheet_safe(value)
                if column in SPREADSHEET_TEXT_FIELDS else value
            )
            for column, value in row.items()
        })
    csv_content = csv_stream.getvalue()
    csv_hash = sha256(csv_content.encode("utf-8")).hexdigest()

    created_at = datetime.now(timezone.utc).isoformat()
    policy = {
        "grouping_key": "source_group generated from normalized procuring_entity + tender_ref",
        "observation_identity": "source_group + case/whitespace-normalized title with punctuation preserved",
        "title_leakage_boundary": "NFKC/casefold titles with Unicode punctuation converted to spaces share a split; this key never deduplicates observations",
        "split_resolution": "holdout wins across source-group and title-linked components",
        "cohort_resolution": "reject conflicting cohorts within a source_group; title-linked cohorts remain distinct",
        "reviewed_record_protection": "reject any reviewed development row that would move to holdout",
        "duplicate_annotations": "merge only when all annotation fields agree; timestamps compare as UTC instants",
        "different_entities": "distinct groups and observations; identical titles still share a split",
        "spreadsheet_safety": "formula-like text fields are apostrophe-prefixed in the CSV; audit retains original values",
    }

    summary = {
        "report_format": "maziwa-road-classifier-reconciliation-summary-v2",
        "status": "RECONCILED",
        "created_at_utc": created_at,
        "input_files": input_summaries,
        "input_records": len(all_entries),
        "unique_source_groups": len(groups),
        "unique_observations": len(reconciled_rows),
        "duplicate_observation_copies_collapsed": duplicate_observation_count,
        "groups_with_split_conflicts": len(conflicting_groups),
        "conflicting_source_groups": conflicting_groups,
        "title_linked_groups": title_linked_groups,
        "title_linked_split_conflicts": len(conflicting_title_components),
        "conflicting_title_component_ids": sorted(conflicting_title_components),
        "groups_remapped_to_holdout": groups_remapped_to_holdout,
        "source_rows_remapped_to_holdout": rows_remapped_to_holdout,
        "reviewed_development_rows_moved": 0,
        "source_groups_by_final_split": group_counts,
        "observations_by_final_split": observation_counts,
        "pending_observations": pending_observations,
        "output_directory": output_dir.name,
        "output_files": {
            "reconciled_csv": "reconciled.csv",
            "audit_json": "audit.json",
            "summary_json": "summary.json",
        },
        "reconciled_csv_sha256": csv_hash,
        "policy": policy,
    }

    audit = {
        "report_format": "maziwa-road-classifier-reconciliation-audit-v2",
        "created_at_utc": created_at,
        "policy": policy,
        "inputs": input_summaries,
        "summary": {
            key: value for key, value in summary.items()
            if key not in {"report_format", "created_at_utc", "input_files", "policy"}
        },
        "title_components": component_audit,
        "group_assignments": group_assignments,
        "observations": observation_audit,
    }

    payloads = {
        "reconciled.csv": csv_content,
        "audit.json": json.dumps(audit, indent=2, sort_keys=True) + "\n",
        "summary.json": json.dumps(summary, indent=2, sort_keys=True) + "\n",
    }

    staging_dir = Path(tempfile.mkdtemp(
        prefix=f".{output_dir.name}.tmp-",
        dir=output_dir.parent,
    ))
    try:
        for filename, content in payloads.items():
            (staging_dir / filename).write_text(content, encoding="utf-8", newline="")

        staged_csv = staging_dir / "reconciled.csv"
        if sha256(staged_csv.read_bytes()).hexdigest() != csv_hash:
            raise ValueError("Staged reconciled CSV fingerprint does not match.")
        staged_rows, _ = _read_input(staged_csv)
        if len(staged_rows) != len(reconciled_rows):
            raise ValueError("Staged reconciled CSV row count does not match.")
        staged_audit = json.loads((staging_dir / "audit.json").read_text(encoding="utf-8"))
        staged_summary = json.loads((staging_dir / "summary.json").read_text(encoding="utf-8"))
        if staged_summary.get("reconciled_csv_sha256") != csv_hash:
            raise ValueError("Staged summary does not match the reconciled CSV.")
        if staged_audit.get("summary", {}).get("reconciled_csv_sha256") != csv_hash:
            raise ValueError("Staged audit does not match the reconciled CSV.")

        if output_dir.exists():
            raise FileExistsError(output_dir)
        os.rename(staging_dir, output_dir)
    except BaseException:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Reconcile road-classifier review CSVs while preventing "
            "source-group and normalized-title split leakage."
        )
    )
    parser.add_argument(
        "--input",
        action="append",
        required=True,
        dest="inputs",
        help="Input review CSV. Repeat this option for each dataset.",
    )
    parser.add_argument(
        "--output-dir",
        required=True,
        help="New destination directory for reconciled.csv, audit.json and summary.json.",
    )
    args = parser.parse_args(argv)

    try:
        summary = reconcile_review_csvs(
            [Path(value) for value in args.inputs],
            Path(args.output_dir),
        )
    except (FileNotFoundError, FileExistsError, ValueError, OSError, csv.Error, UnicodeError) as error:
        print(f"RECONCILIATION FAILED: {error}", file=sys.stderr)
        return 2

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
