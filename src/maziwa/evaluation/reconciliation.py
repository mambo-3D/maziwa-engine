"""
Reconcile multiple road-classifier review CSVs without split leakage.

The tool preserves original inputs, applies a conservative holdout-wins policy
at source_group level, and deduplicates only identical group/title observations.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
from typing import Any

from maziwa.evaluation.road_classifier import LABELS, VALID_LABEL_BASES


REVIEW_COLUMNS = (
    "record_id",
    "title",
    "gold_label",
    "split",
    "cohort",
    "source_group",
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


def _sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalise_title(value: str) -> str:
    """Normalize case and whitespace while preserving punctuation and words."""
    return " ".join(value.casefold().split())


def _annotation_signature(row: dict[str, str]) -> tuple[str, ...]:
    """Return fields that must agree before duplicate observations can merge."""
    return tuple(
        (row.get(field) or "").strip()
        for field in ANNOTATION_FIELDS
    )


def _read_input(path: Path) -> tuple[list[dict[str, str]], dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(path)

    source_hash = _sha256_file(path)
    with path.open("r", newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise ValueError(f"Input CSV is empty or has no header: {path}")
        missing = sorted(REQUIRED_COLUMNS - set(reader.fieldnames))
        if missing:
            raise ValueError(
                f"Input CSV {path} is missing required columns: {missing}"
            )

        rows: list[dict[str, str]] = []
        for line_number, raw in enumerate(reader, start=2):
            row = {
                column: (raw.get(column) or "")
                for column in REVIEW_COLUMNS
            }
            record_id = row["record_id"].strip()
            title = row["title"].strip()
            split = row["split"].strip().casefold()
            cohort = row["cohort"].strip().upper()
            source_group = row["source_group"].strip()
            source_reference = row["source_reference"].strip()
            status = row["review_status"].strip().upper()

            if not record_id:
                raise ValueError(
                    f"{path}: line {line_number} has an empty record_id."
                )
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
                    f"{path}: line {line_number} has invalid review_status "
                    f"{status!r}."
                )

            gold_label = row["gold_label"].strip().upper()
            label_basis = row["label_basis"].strip().upper()
            reviewer = row["reviewer"].strip()
            reviewed_at = row["reviewed_at_utc"].strip()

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
                    raise ValueError(
                        f"{path}: line {line_number} has no reviewer."
                    )
                try:
                    parsed_timestamp = datetime.fromisoformat(
                        reviewed_at.replace("Z", "+00:00")
                    )
                except ValueError as error:
                    raise ValueError(
                        f"{path}: line {line_number} has an invalid "
                        "reviewed_at_utc timestamp."
                    ) from error
                if (
                    parsed_timestamp.tzinfo is None
                    or parsed_timestamp.utcoffset() is None
                ):
                    raise ValueError(
                        f"{path}: line {line_number} reviewed_at_utc "
                        "must include a timezone."
                    )

            row["record_id"] = record_id
            row["title"] = title
            row["split"] = split
            row["cohort"] = cohort
            row["source_group"] = source_group
            row["source_reference"] = source_reference
            row["review_status"] = status
            row["gold_label"] = gold_label
            row["label_basis"] = label_basis
            row["reviewer"] = reviewer
            row["reviewed_at_utc"] = reviewed_at
            rows.append(row)

    return rows, {
        "file": path.name,
        "sha256": source_hash,
        "records": len(rows),
        "unique_source_groups": len({row["source_group"] for row in rows}),
    }


def reconcile_review_csvs(
    input_paths: list[Path],
    output_path: Path,
    audit_path: Path,
    summary_path: Path,
) -> dict[str, Any]:
    """
    Reconcile two or more review CSVs and write a unique-observation dataset.

    A source_group is assigned to holdout if any input row places it there.
    Identical (source_group, normalized title) observations are collapsed only
    when their review annotations agree. Different titles in a group remain
    separate observations but inherit the group's reconciled split.
    """
    paths = [Path(path) for path in input_paths]
    if len(paths) < 2:
        raise ValueError("At least two input CSV files are required.")

    resolved_inputs = [path.resolve() for path in paths]
    if len(set(resolved_inputs)) != len(resolved_inputs):
        raise ValueError("The same input file was supplied more than once.")

    outputs = [Path(output_path), Path(audit_path), Path(summary_path)]
    resolved_outputs = [path.resolve() for path in outputs]
    if len(set(resolved_outputs)) != len(resolved_outputs):
        raise ValueError("Output, audit and summary paths must be different.")
    if set(resolved_inputs) & set(resolved_outputs):
        raise ValueError("Output paths must not overwrite any input CSV.")

    for path in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise FileExistsError(path)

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
    for entry in all_entries:
        row = entry["row"]
        group = row["source_group"]
        groups.setdefault(group, []).append(entry)
        key = (group, _normalise_title(row["title"]))
        observations.setdefault(key, []).append(entry)

    group_assignments: dict[str, dict[str, Any]] = {}
    for group, entries in sorted(groups.items()):
        splits = sorted({entry["row"]["split"] for entry in entries})
        cohorts = sorted({entry["row"]["cohort"] for entry in entries})
        if len(cohorts) != 1:
            raise ValueError(
                f"Source group {group!r} crosses cohort boundaries: {cohorts}. "
                "Resolve the cohort conflict manually; no cohort is preferred."
            )

        # Conservative rule: holdout wins, so no group leaks into development.
        final_split = "holdout" if "holdout" in splits else "development"
        group_assignments[group] = {
            "source_splits": splits,
            "final_split": final_split,
            "cohort": cohorts[0],
            "source_rows": len(entries),
            "observation_count": len({
                _normalise_title(entry["row"]["title"])
                for entry in entries
            }),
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

        # Stable canonical record choice: independent of input argument order.
        ordered = sorted(
            entries,
            key=lambda entry: (
                entry["row"]["source_reference"].casefold(),
                entry["input_file"].casefold(),
                entry["input_sha256"],
                entry["row"]["record_id"],
            ),
        )
        canonical = ordered[0]
        final_split = group_assignments[group]["final_split"]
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
            "final_split": final_split,
            "cohort": output_row["cohort"],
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
        group for group, item in group_assignments.items()
        if len(item["source_splits"]) > 1
    ]
    remapped_source_rows = sum(
        entry["row"]["split"] != group_assignments[
            entry["row"]["source_group"]
        ]["final_split"]
        for entry in all_entries
    )

    group_counts = {
        split: sum(
            item["final_split"] == split
            for item in group_assignments.values()
        )
        for split in sorted(VALID_SPLITS)
    }
    observation_counts = {
        split: sum(row["split"] == split for row in reconciled_rows)
        for split in sorted(VALID_SPLITS)
    }
    pending_observations = sum(
        row["review_status"] == "PENDING" for row in reconciled_rows
    )

    csv_stream = io.StringIO(newline="")
    writer = csv.DictWriter(csv_stream, fieldnames=REVIEW_COLUMNS)
    writer.writeheader()
    writer.writerows(reconciled_rows)
    csv_content = csv_stream.getvalue()
    csv_hash = sha256(csv_content.encode("utf-8")).hexdigest()

    created_at = datetime.now(timezone.utc).isoformat()
    summary = {
        "report_format": "maziwa-road-classifier-reconciliation-summary-v1",
        "status": "RECONCILED",
        "created_at_utc": created_at,
        "input_files": input_summaries,
        "input_records": len(all_entries),
        "unique_source_groups": len(groups),
        "unique_observations": len(reconciled_rows),
        "duplicate_observation_copies_collapsed": duplicate_observation_count,
        "groups_with_split_conflicts": len(conflicting_groups),
        "conflicting_source_groups": conflicting_groups,
        "source_rows_remapped_to_holdout": remapped_source_rows,
        "source_groups_by_final_split": group_counts,
        "observations_by_final_split": observation_counts,
        "pending_observations": pending_observations,
        "output_files": {
            "reconciled_csv": Path(output_path).name,
            "audit_json": Path(audit_path).name,
            "summary_json": Path(summary_path).name,
        },
        "reconciled_csv_sha256": csv_hash,
        "policy": {
            "grouping_key": "source_group",
            "observation_identity": "source_group + normalized title",
            "split_resolution": "holdout wins if any source assigns holdout",
            "cohort_resolution": "reject conflicting cohort assignments",
            "duplicate_annotations": (
                "merge only when all review annotation fields agree"
            ),
            "different_titles_in_same_group": (
                "retain as separate observations under the same final split"
            ),
        },
    }

    audit = {
        "report_format": "maziwa-road-classifier-reconciliation-audit-v1",
        "created_at_utc": created_at,
        "policy": summary["policy"],
        "inputs": input_summaries,
        "summary": {
            key: value for key, value in summary.items()
            if key not in {"report_format", "created_at_utc", "input_files", "policy"}
        },
        "group_assignments": group_assignments,
        "observations": observation_audit,
    }

    payloads = [
        (Path(output_path), csv_content),
        (Path(audit_path), json.dumps(audit, indent=2, sort_keys=True) + "\n"),
        (Path(summary_path), json.dumps(summary, indent=2, sort_keys=True) + "\n"),
    ]

    created_paths: list[Path] = []
    try:
        for path, content in payloads:
            with path.open("x", encoding="utf-8", newline="") as stream:
                created_paths.append(path)
                stream.write(content)
    except Exception:
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Reconcile road-classifier review CSVs while preventing "
            "source-group split leakage."
        )
    )
    parser.add_argument(
        "--input",
        action="append",
        required=True,
        dest="inputs",
        help="Input review CSV. Repeat this option for each dataset.",
    )
    parser.add_argument("--output", required=True, help="Reconciled review CSV.")
    parser.add_argument("--audit-output", required=True, help="Detailed audit JSON.")
    parser.add_argument(
        "--summary-output",
        required=True,
        help="Reconciliation summary JSON.",
    )
    args = parser.parse_args(argv)

    try:
        summary = reconcile_review_csvs(
            [Path(value) for value in args.inputs],
            Path(args.output),
            Path(args.audit_output),
            Path(args.summary_output),
        )
    except (FileNotFoundError, FileExistsError, ValueError, OSError) as error:
        print(f"RECONCILIATION FAILED: {error}", file=sys.stderr)
        return 2

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
