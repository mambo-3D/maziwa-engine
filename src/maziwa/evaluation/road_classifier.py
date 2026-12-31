"""
Evaluation utilities for Maziwa's title-only road-work classifier.

The evaluator uses manually reviewed labels. It never trains or changes the
classifier, and reports representative and challenge cohorts separately.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import mean
from typing import Any

from maziwa.ingestion.road_classifier import (
    RoadWorkCategory,
    classify_road_work,
)
from maziwa.evaluation.title_normalization import normalize_title_for_split_link


LABELS = tuple(category.value for category in RoadWorkCategory)
CANDIDATE_LABELS = {
    RoadWorkCategory.DIRECT_ROAD_WORK.value,
    RoadWorkCategory.RELATED_INFRASTRUCTURE.value,
    RoadWorkCategory.POSSIBLE_MATCH.value,
}
VALID_SPLITS = {"development", "holdout"}
VALID_COHORTS = {"REPRESENTATIVE", "CHALLENGE"}
VALID_REVIEW_STATUSES = {"PENDING", "REVIEWED", "ADJUDICATED"}
VALID_LABEL_BASES = {"TITLE_ONLY", "FULL_NOTICE"}

REQUIRED_COLUMNS = {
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
}


def _parse_review_timestamp(value: str, record_id: str) -> None:
    """Require an ISO-8601 timestamp with an explicit timezone."""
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


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _classification_metrics(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute a fixed-label confusion matrix and screening metrics."""
    confusion = {
        actual: {predicted: 0 for predicted in LABELS}
        for actual in LABELS
    }
    for row in rows:
        confusion[row["gold_label"]][row["predicted_label"]] += 1

    per_class: dict[str, dict[str, float | int]] = {}
    for label in LABELS:
        true_positive = confusion[label][label]
        false_positive = sum(
            confusion[actual][label]
            for actual in LABELS
            if actual != label
        )
        false_negative = sum(
            confusion[label][predicted]
            for predicted in LABELS
            if predicted != label
        )
        precision = _ratio(true_positive, true_positive + false_positive)
        recall = _ratio(true_positive, true_positive + false_negative)
        f1 = _ratio(2 * precision * recall, precision + recall)
        per_class[label] = {
            "support": sum(confusion[label].values()),
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }

    total = len(rows)
    correct = sum(confusion[label][label] for label in LABELS)
    macro_precision = mean(item["precision"] for item in per_class.values())
    macro_recall = mean(item["recall"] for item in per_class.values())
    macro_f1 = mean(item["f1"] for item in per_class.values())

    actual_candidates = [
        row for row in rows if row["gold_label"] in CANDIDATE_LABELS
    ]
    predicted_candidates = [
        row for row in rows if row["predicted_label"] in CANDIDATE_LABELS
    ]
    correctly_detected_candidates = [
        row for row in actual_candidates
        if row["predicted_label"] in CANDIDATE_LABELS
    ]
    false_candidate_inclusions = [
        row for row in predicted_candidates
        if row["gold_label"] not in CANDIDATE_LABELS
    ]
    actual_not_road = [
        row for row in rows
        if row["gold_label"] == RoadWorkCategory.NOT_ROAD_WORK.value
    ]

    misclassified = [
        {
            "record_id": row["record_id"],
            "title": row["title"],
            "gold_label": row["gold_label"],
            "predicted_label": row["predicted_label"],
            "source_reference": row["source_reference"],
        }
        for row in rows
        if row["gold_label"] != row["predicted_label"]
    ]

    return {
        "samples": total,
        "accuracy": _ratio(correct, total),
        "macro_precision": macro_precision,
        "macro_recall": macro_recall,
        "macro_f1": macro_f1,
        "per_class": per_class,
        "confusion_matrix": confusion,
        "candidate_detection": {
            "candidate_precision": _ratio(
                len(correctly_detected_candidates),
                len(predicted_candidates),
            ),
            "candidate_recall": _ratio(
                len(correctly_detected_candidates),
                len(actual_candidates),
            ),
            "actual_candidate_count": len(actual_candidates),
            "predicted_candidate_count": len(predicted_candidates),
            "missed_candidate_count": (
                len(actual_candidates) - len(correctly_detected_candidates)
            ),
            "false_candidate_count": len(false_candidate_inclusions),
            "not_road_false_positive_rate": _ratio(
                len(false_candidate_inclusions),
                len(actual_not_road),
            ),
        },
        "misclassified_records": misclassified,
    }


def evaluate_road_classifier_csv(input_path: Path) -> dict[str, Any]:
    """
    Evaluate the current classifier against a reviewed CSV dataset.

    PENDING rows are counted but excluded from metrics. All rows pass a data-
    quality gate: a source group or normalized title may not cross development
    and holdout. This catches accidental dataset mistakes; it is not a security
    guarantee. Results are grouped by split and cohort.
    """
    input_path = Path(input_path)
    if not input_path.is_file():
        raise FileNotFoundError(input_path)

    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    group_partitions: dict[str, tuple[str, str]] = {}
    title_splits: dict[str, tuple[str, str]] = {}
    pending_count = 0

    with input_path.open("r", newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames:
            raise ValueError("Evaluation CSV is empty or has no header.")

        missing = sorted(REQUIRED_COLUMNS - set(reader.fieldnames))
        if missing:
            raise ValueError(f"Evaluation CSV is missing columns: {missing}")

        for line_number, raw in enumerate(reader, start=2):
            record_id = (raw.get("record_id") or "").strip()
            if not record_id:
                raise ValueError(
                    f"CSV line {line_number} has an empty record_id."
                )
            if record_id in seen_ids:
                raise ValueError(f"Duplicate record_id: {record_id!r}")
            seen_ids.add(record_id)

            status = (raw.get("review_status") or "").strip().upper()
            if status not in VALID_REVIEW_STATUSES:
                raise ValueError(
                    f"Record {record_id!r} has invalid review_status {status!r}."
                )

            title = (raw.get("title") or "").strip()
            split = (raw.get("split") or "").strip().lower()
            cohort = (raw.get("cohort") or "").strip().upper()
            source_group = (raw.get("source_group") or "").strip()
            source_reference = (raw.get("source_reference") or "").strip()

            if not title:
                raise ValueError(f"Record {record_id!r} has an empty title.")
            if split not in VALID_SPLITS:
                raise ValueError(
                    f"Record {record_id!r} has invalid split {split!r}."
                )
            if cohort not in VALID_COHORTS:
                raise ValueError(
                    f"Record {record_id!r} has invalid cohort {cohort!r}."
                )
            if not source_group or not source_reference:
                raise ValueError(
                    f"Record {record_id!r} requires source_group and source_reference."
                )

            title_key = normalize_title_for_split_link(title)
            if not title_key:
                raise ValueError(
                    f"Record {record_id!r} has no searchable title characters."
                )
            prior_title = title_splits.get(title_key)
            if prior_title is not None and prior_title[0] != split:
                raise ValueError(
                    "Data-quality gate rejected title split leakage: "
                    f"records {prior_title[1]!r} ({prior_title[0]}) and "
                    f"{record_id!r} ({split}) share normalized title {title_key!r}."
                )
            title_splits.setdefault(title_key, (split, record_id))

            partition = (split, cohort)
            prior_partition = group_partitions.setdefault(source_group, partition)
            if prior_partition != partition:
                raise ValueError(
                    f"Source group {source_group!r} crosses split/cohort partitions."
                )

            if status == "PENDING":
                pending_count += 1
                continue

            gold_label = (raw.get("gold_label") or "").strip().upper()
            label_basis = (raw.get("label_basis") or "").strip().upper()
            reviewer = (raw.get("reviewer") or "").strip()
            reviewed_at = (raw.get("reviewed_at_utc") or "").strip()

            if gold_label not in LABELS:
                raise ValueError(
                    f"Record {record_id!r} has invalid gold_label {gold_label!r}."
                )
            if label_basis not in VALID_LABEL_BASES:
                raise ValueError(
                    f"Record {record_id!r} has invalid label_basis {label_basis!r}."
                )
            if not reviewer:
                raise ValueError(f"Record {record_id!r} requires a reviewer.")
            _parse_review_timestamp(reviewed_at, record_id)

            assessment = classify_road_work(title)
            records.append({
                "record_id": record_id,
                "title": title,
                "gold_label": gold_label,
                "split": split,
                "cohort": cohort,
                "source_group": source_group,
                "source_reference": source_reference,
                "label_basis": label_basis,
                "reviewer": reviewer,
                "reviewed_at_utc": reviewed_at,
                "predicted_label": assessment.category.value,
                "reason": assessment.reason,
            })

    if not records:
        if not pending_count:
            raise ValueError(
                "The evaluation CSV contains no data rows. "
                "Add records or regenerate the review sample."
            )

        return {
            "report_format": "maziwa-road-classifier-evaluation-v1",
            "status": "AWAITING_REVIEW",
            "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
            "classifier": "maziwa.ingestion.road_classifier.classify_road_work",
            "input_filename": input_path.name,
            "reviewed_records": 0,
            "pending_records_excluded": pending_count,
            "evaluation_groups": [],
            "message": (
                "No accuracy metrics were calculated because every data row "
                "is still PENDING. Add human-reviewed gold labels and review "
                "metadata before evaluating."
            ),
            "interpretation": {
                "candidate_labels": sorted(CANDIDATE_LABELS),
                "required_review_fields": [
                    "gold_label",
                    "label_basis",
                    "reviewer",
                    "reviewed_at_utc",
                    "review_status",
                ],
            },
        }

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in records:
        grouped.setdefault((record["split"], record["cohort"]), []).append(record)

    evaluations = []
    for (split, cohort), group_rows in sorted(grouped.items()):
        metrics = _classification_metrics(group_rows)
        low_support = [
            label for label, values in metrics["per_class"].items()
            if values["support"] < 5
        ]
        evaluations.append({
            "split": split,
            "cohort": cohort,
            "label_basis_counts": {
                basis: sum(row["label_basis"] == basis for row in group_rows)
                for basis in sorted(VALID_LABEL_BASES)
            },
            "warnings": (
                [f"Low class support (<5): {', '.join(low_support)}"]
                if low_support else []
            ),
            **metrics,
        })

    return {
        "report_format": "maziwa-road-classifier-evaluation-v1",
        "status": "EVALUATED",
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "classifier": "maziwa.ingestion.road_classifier.classify_road_work",
        "input_filename": input_path.name,
        "reviewed_records": len(records),
        "pending_records_excluded": pending_count,
        "evaluation_groups": evaluations,
        "interpretation": {
            "representative_cohort": (
                "Use REPRESENTATIVE results as the estimate of performance on "
                "the sampled procurement population. CHALLENGE results are a "
                "separate stress test and must not be pooled with it."
            ),
            "holdout": (
                "Do not tune rules against HOLDOUT results. If rules change "
                "after inspecting holdout errors, create a new untouched holdout."
            ),
            "candidate_labels": sorted(CANDIDATE_LABELS),
        },
    }


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point for reviewed CSV evaluation."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Evaluate Maziwa's road-work title classifier against reviewed CSV labels."
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Reviewed road-classifier CSV dataset.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional JSON report destination. Existing files are never overwritten.",
    )
    args = parser.parse_args(argv)

    report = evaluate_road_classifier_csv(args.input)
    rendered = json.dumps(report, indent=2, ensure_ascii=False) + "\n"

    if args.output is None:
        print(rendered, end="")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as destination:
            destination.write(rendered)
        print(f"Evaluation report written to {args.output}")

    if report["status"] == "AWAITING_REVIEW":
        import sys

        print(
            "NOT EVALUATED: "
            f"{report['pending_records_excluded']} rows are still PENDING. "
            "Review at least one row before calculating classifier metrics. "
            "No accuracy score has been produced.",
            file=sys.stderr,
        )
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
