"""Tests for leakage-safe reconciliation of road-classifier review CSVs."""

import csv
import hashlib
import json
from pathlib import Path

import pytest

from maziwa.evaluation.reconciliation import (
    REVIEW_COLUMNS,
    main,
    reconcile_review_csvs,
)


def _row(record_id, title, group, split="development", **overrides):
    row = {
        "record_id": record_id,
        "title": title,
        "gold_label": "",
        "split": split,
        "cohort": "REPRESENTATIVE",
        "source_group": group,
        "source_reference": f"source.xlsx#row={record_id}",
        "label_basis": "",
        "reviewer": "",
        "reviewed_at_utc": "",
        "review_status": "PENDING",
        "notes": "",
    }
    row.update(overrides)
    return row


def _write_csv(path: Path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=REVIEW_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def _run(tmp_path, first_rows, second_rows):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    output = tmp_path / "reconciled.csv"
    audit = tmp_path / "audit.json"
    summary = tmp_path / "summary.json"
    _write_csv(first, first_rows)
    _write_csv(second, second_rows)
    result = reconcile_review_csvs([first, second], output, audit, summary)
    with output.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    return result, rows, json.loads(audit.read_text()), json.loads(summary.read_text())


def test_holdout_wins_and_identical_observations_are_collapsed(tmp_path):
    result, rows, audit, summary = _run(
        tmp_path,
        [
            _row("a1", "Repair of rural access road", "group-1", "development"),
            _row("a2", "Construction of a bridge", "group-2", "holdout"),
        ],
        [
            _row("b1", "Repair of rural access road", "group-1", "holdout"),
            _row("b2", "Construction of a bridge", "group-2", "holdout"),
        ],
    )

    assert len(rows) == 2
    assert {row["source_group"]: row["split"] for row in rows} == {
        "group-1": "holdout",
        "group-2": "holdout",
    }
    assert result["input_records"] == 4
    assert result["unique_source_groups"] == 2
    assert result["unique_observations"] == 2
    assert result["duplicate_observation_copies_collapsed"] == 2
    assert result["groups_with_split_conflicts"] == 1
    assert result["source_rows_remapped_to_holdout"] == 1
    assert audit["group_assignments"]["group-1"]["source_splits"] == [
        "development",
        "holdout",
    ]
    assert len(audit["observations"][1]["source_records"]) == 2
    assert summary["status"] == "RECONCILED"
    assert summary["reconciled_csv_sha256"] == hashlib.sha256(
        (tmp_path / "reconciled.csv").read_bytes()
    ).hexdigest()
    assert audit["summary"]["reconciled_csv_sha256"] == summary[
        "reconciled_csv_sha256"
    ]


def test_different_titles_in_one_group_are_retained_and_share_split(tmp_path):
    _, rows, audit, _ = _run(
        tmp_path,
        [
            _row("a1", "Repair of rural access road", "family-1", "development"),
            _row("a2", "Repair of rural access road addendum", "family-1", "development"),
        ],
        [
            _row("b1", "Repair of rural access road", "family-1", "holdout"),
        ],
    )

    family_rows = [row for row in rows if row["source_group"] == "family-1"]
    assert len(family_rows) == 2
    assert {row["split"] for row in family_rows} == {"holdout"}
    assert audit["group_assignments"]["family-1"]["observation_count"] == 2


def test_shared_group_with_different_cohorts_is_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "A road title", "group-1")])
    _write_csv(second, [
        _row("b1", "A road title", "group-1", cohort="CHALLENGE")
    ])

    with pytest.raises(ValueError, match="crosses cohort boundaries"):
        reconcile_review_csvs(
            [first, second],
            tmp_path / "out.csv",
            tmp_path / "audit.json",
            tmp_path / "summary.json",
        )


def test_duplicate_observation_with_conflicting_gold_labels_is_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    reviewed = {
        "gold_label": "DIRECT_ROAD_WORK",
        "label_basis": "TITLE_ONLY",
        "reviewer": "reviewer-01",
        "reviewed_at_utc": "2026-12-31T08:00:00+03:00",
        "review_status": "REVIEWED",
    }
    contradictory = dict(reviewed, gold_label="NOT_ROAD_WORK")
    _write_csv(first, [
        _row("a1", "Repair of rural access road", "group-1", **reviewed)
    ])
    _write_csv(second, [
        _row("b1", "Repair of rural access road", "group-1", **contradictory)
    ])

    with pytest.raises(ValueError, match="conflicting review annotations"):
        reconcile_review_csvs(
            [first, second],
            tmp_path / "out.csv",
            tmp_path / "audit.json",
            tmp_path / "summary.json",
        )


def test_duplicate_record_ids_are_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("same-id", "Title A", "group-1")])
    _write_csv(second, [_row("same-id", "Title B", "group-2")])

    with pytest.raises(ValueError, match="Duplicate record_id"):
        reconcile_review_csvs(
            [first, second],
            tmp_path / "out.csv",
            tmp_path / "audit.json",
            tmp_path / "summary.json",
        )


def test_invalid_split_and_empty_source_group_are_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1", "test")])
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="invalid split"):
        reconcile_review_csvs(
            [first, second],
            tmp_path / "out.csv",
            tmp_path / "audit.json",
            tmp_path / "summary.json",
        )


def test_pending_row_with_review_metadata_is_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [
        _row(
            "a1",
            "Title A",
            "group-1",
            reviewer="reviewer-01",
        )
    ])
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="PENDING but contains review metadata"):
        reconcile_review_csvs(
            [first, second],
            tmp_path / "out.csv",
            tmp_path / "audit.json",
            tmp_path / "summary.json",
        )


def test_reviewed_row_requires_timezone_aware_timestamp(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [
        _row(
            "a1",
            "Title A",
            "group-1",
            gold_label="DIRECT_ROAD_WORK",
            label_basis="TITLE_ONLY",
            reviewer="reviewer-01",
            reviewed_at_utc="2026-12-31T08:00:00",
            review_status="REVIEWED",
        )
    ])
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="must include a timezone"):
        reconcile_review_csvs(
            [first, second],
            tmp_path / "out.csv",
            tmp_path / "audit.json",
            tmp_path / "summary.json",
        )


def test_at_least_two_inputs_are_required(tmp_path):
    with pytest.raises(ValueError, match="At least two"):
        reconcile_review_csvs(
            [tmp_path / "one.csv"],
            tmp_path / "out.csv",
            tmp_path / "audit.json",
            tmp_path / "summary.json",
        )


def test_output_paths_cannot_overwrite_inputs_or_each_other(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1")])
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="must not overwrite"):
        reconcile_review_csvs(
            [first, second], first, tmp_path / "audit.json",
            tmp_path / "summary.json"
        )

    with pytest.raises(ValueError, match="must be different"):
        reconcile_review_csvs(
            [first, second], tmp_path / "out.csv",
            tmp_path / "same.json", tmp_path / "same.json"
        )


def test_existing_outputs_are_never_overwritten(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    output = tmp_path / "out.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1")])
    _write_csv(second, [_row("b1", "Title B", "group-2")])
    output.write_text("keep", encoding="utf-8")

    with pytest.raises(FileExistsError):
        reconcile_review_csvs(
            [first, second], output,
            tmp_path / "audit.json", tmp_path / "summary.json"
        )
    assert output.read_text(encoding="utf-8") == "keep"


def test_reconciliation_is_independent_of_input_argument_order(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("z1", "Same title", "group-1")])
    _write_csv(second, [_row("a1", "Same title", "group-1", "holdout")])

    out_a = tmp_path / "out-a.csv"
    audit_a = tmp_path / "audit-a.json"
    summary_a = tmp_path / "summary-a.json"
    out_b = tmp_path / "out-b.csv"
    audit_b = tmp_path / "audit-b.json"
    summary_b = tmp_path / "summary-b.json"

    reconcile_review_csvs(
        [first, second], out_a, audit_a, summary_a
    )
    reconcile_review_csvs(
        [second, first], out_b, audit_b, summary_b
    )

    with out_a.open(newline="", encoding="utf-8") as stream:
        rows_a = list(csv.DictReader(stream))
    with out_b.open(newline="", encoding="utf-8") as stream:
        rows_b = list(csv.DictReader(stream))

    assert rows_a == rows_b
    assert rows_a[0]["record_id"] == "a1"
    assert rows_a[0]["split"] == "holdout"


def test_cli_writes_all_three_artifacts(tmp_path, capsys):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1")])
    _write_csv(second, [_row("b1", "Title B", "group-2", "holdout")])

    output = tmp_path / "reconciled.csv"
    audit = tmp_path / "audit.json"
    summary = tmp_path / "summary.json"

    code = main([
        "--input", str(first),
        "--input", str(second),
        "--output", str(output),
        "--audit-output", str(audit),
        "--summary-output", str(summary),
    ])

    captured = capsys.readouterr()
    assert code == 0
    assert "RECONCILED" in captured.out
    assert output.is_file()
    assert audit.is_file()
    assert summary.is_file()
    assert json.loads(summary.read_text())["unique_observations"] == 2
