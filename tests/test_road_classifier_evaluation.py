"""Tests for reviewed-data evaluation of the road-work classifier."""

import csv
import json
from pathlib import Path

import pytest

from maziwa.evaluation.road_classifier import (
    evaluate_road_classifier_csv,
    main,
)


FIELDS = [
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
]


def _row(record_id, title, label, *, group=None, split="development",
         cohort="REPRESENTATIVE", status="REVIEWED", basis="FULL_NOTICE"):
    return {
        "record_id": record_id,
        "title": title,
        "gold_label": label,
        "split": split,
        "cohort": cohort,
        "source_group": group or record_id,
        "source_reference": f"https://example.invalid/{record_id}",
        "label_basis": basis,
        "reviewer": "reviewer-01",
        "reviewed_at_utc": "2026-12-31T08:00:00+03:00",
        "review_status": status,
        "notes": "",
    }


def _write_csv(path: Path, rows):
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def test_evaluator_calculates_classification_and_candidate_metrics(tmp_path):
    path = tmp_path / "labels.csv"
    _write_csv(path, [
        _row("1", "Repair of rural access road", "DIRECT_ROAD_WORK"),
        _row("2", "Construction of a bridge", "RELATED_INFRASTRUCTURE"),
        _row("3", "Supply of road safety signs", "POSSIBLE_MATCH"),
        _row("4", "Purchase of office computers", "NOT_ROAD_WORK"),
        _row("5", "Construction of classroom near main road", "NOT_ROAD_WORK"),
    ])

    report = evaluate_road_classifier_csv(path)
    group = report["evaluation_groups"][0]

    assert report["reviewed_records"] == 5
    assert group["samples"] == 5
    assert group["confusion_matrix"]["DIRECT_ROAD_WORK"]["DIRECT_ROAD_WORK"] == 1
    assert group["candidate_detection"]["actual_candidate_count"] == 3
    assert group["candidate_detection"]["candidate_recall"] == 1.0
    assert group["candidate_detection"]["not_road_false_positive_rate"] == 0.0
    assert group["misclassified_records"] == []


def test_pending_rows_are_excluded_and_reported(tmp_path):
    path = tmp_path / "pending.csv"
    _write_csv(path, [
        _row("1", "Repair of rural access road", "DIRECT_ROAD_WORK"),
        _row("2", "Unreviewed title", "", status="PENDING"),
    ])

    report = evaluate_road_classifier_csv(path)

    assert report["reviewed_records"] == 1
    assert report["pending_records_excluded"] == 1


def test_representative_and_challenge_cohorts_are_not_pooled(tmp_path):
    path = tmp_path / "cohorts.csv"
    _write_csv(path, [
        _row("1", "Repair of rural access road", "DIRECT_ROAD_WORK",
             cohort="REPRESENTATIVE"),
        _row("2", "Construction of classroom near main road", "NOT_ROAD_WORK",
             cohort="CHALLENGE"),
    ])

    report = evaluate_road_classifier_csv(path)

    assert {(item["split"], item["cohort"]) for item in report["evaluation_groups"]} == {
        ("development", "REPRESENTATIVE"),
        ("development", "CHALLENGE"),
    }


def test_same_source_group_cannot_cross_development_and_holdout(tmp_path):
    path = tmp_path / "leakage.csv"
    _write_csv(path, [
        _row("1", "Repair of rural access road", "DIRECT_ROAD_WORK",
             group="same-tender-family", split="development"),
        _row("2", "Repair of rural access road — addendum", "DIRECT_ROAD_WORK",
             group="same-tender-family", split="holdout"),
    ])

    with pytest.raises(ValueError, match="crosses split/cohort"):
        evaluate_road_classifier_csv(path)


def test_same_source_group_cannot_cross_representative_and_challenge(tmp_path):
    path = tmp_path / "cohort-leakage.csv"
    _write_csv(path, [
        _row("1", "Repair of rural access road", "DIRECT_ROAD_WORK",
             group="same-family", cohort="REPRESENTATIVE"),
        _row("2", "Repair of rural access road", "DIRECT_ROAD_WORK",
             group="same-family", cohort="CHALLENGE"),
    ])

    with pytest.raises(ValueError, match="crosses split/cohort"):
        evaluate_road_classifier_csv(path)


@pytest.mark.parametrize(
    "field,value,error",
    [
        ("gold_label", "MAYBE", "invalid gold_label"),
        ("split", "test", "invalid split"),
        ("cohort", "MIXED", "invalid cohort"),
        ("label_basis", "GUESSED", "invalid label_basis"),
        ("reviewed_at_utc", "2026-12-31T08:00:00", "must include a timezone"),
    ],
)
def test_invalid_label_metadata_is_rejected(tmp_path, field, value, error):
    path = tmp_path / "invalid.csv"
    row = _row("1", "Repair of rural access road", "DIRECT_ROAD_WORK")
    row[field] = value
    _write_csv(path, [row])

    with pytest.raises(ValueError, match=error):
        evaluate_road_classifier_csv(path)


def test_duplicate_record_ids_are_rejected(tmp_path):
    path = tmp_path / "duplicates.csv"
    row = _row("same-id", "Repair of rural access road", "DIRECT_ROAD_WORK")
    _write_csv(path, [row, dict(row)])

    with pytest.raises(ValueError, match="Duplicate record_id"):
        evaluate_road_classifier_csv(path)


def test_missing_dataset_file_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        evaluate_road_classifier_csv(tmp_path / "missing.csv")


def test_source_group_can_appear_multiple_times_within_one_split(tmp_path):
    path = tmp_path / "same-split.csv"
    _write_csv(path, [
        _row("1", "Repair of rural access road", "DIRECT_ROAD_WORK",
             group="same-family"),
        _row("2", "Repair of rural access road — amended deadline", "DIRECT_ROAD_WORK",
             group="same-family"),
    ])

    report = evaluate_road_classifier_csv(path)

    assert report["reviewed_records"] == 2



def test_all_pending_rows_return_awaiting_review_without_fake_metrics(tmp_path):
    path = tmp_path / "all-pending.csv"
    _write_csv(path, [
        _row("1", "Repair of rural access road", "", status="PENDING"),
        _row("2", "Construction of a classroom", "", status="PENDING"),
    ])

    report = evaluate_road_classifier_csv(path)

    assert report["status"] == "AWAITING_REVIEW"
    assert report["reviewed_records"] == 0
    assert report["pending_records_excluded"] == 2
    assert report["evaluation_groups"] == []
    assert "No accuracy metrics were calculated" in report["message"]


def test_cli_reports_pending_state_without_traceback_and_saves_json(tmp_path, capsys):
    path = tmp_path / "all-pending.csv"
    output = tmp_path / "reports" / "evaluation.json"
    _write_csv(path, [
        _row("1", "Repair of rural access road", "", status="PENDING"),
    ])

    result = main(["--input", str(path), "--output", str(output)])

    captured = capsys.readouterr()
    saved = json.loads(output.read_text(encoding="utf-8"))

    assert result == 2
    assert "NOT EVALUATED" in captured.err
    assert "1 rows are still PENDING" in captured.err
    assert saved["status"] == "AWAITING_REVIEW"
    assert saved["reviewed_records"] == 0
    assert saved["evaluation_groups"] == []
