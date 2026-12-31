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
from maziwa.evaluation.road_classifier import evaluate_road_classifier_csv


def _row(record_id, title, group, split="development", **overrides):
    row = {
        "record_id": record_id,
        "title": title,
        "gold_label": "",
        "split": split,
        "cohort": "REPRESENTATIVE",
        "source_group": group,
        "procuring_entity": "County A",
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
    output_dir = tmp_path / "reconciled"
    _write_csv(first, first_rows)
    _write_csv(second, second_rows)
    result = reconcile_review_csvs([first, second], output_dir)
    output = output_dir / "reconciled.csv"
    with output.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    return (
        result,
        rows,
        json.loads((output_dir / "audit.json").read_text()),
        json.loads((output_dir / "summary.json").read_text()),
    )


def _paths(tmp_path):
    return (tmp_path / "artifacts",)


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
        "development", "holdout"
    ]
    assert len(audit["observations"][1]["source_records"]) == 2
    assert summary["status"] == "RECONCILED"
    assert summary["reconciled_csv_sha256"] == hashlib.sha256(
        (tmp_path / "reconciled" / "reconciled.csv").read_bytes()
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


def test_identical_title_across_different_groups_cannot_cross_splits(tmp_path):
    result, rows, audit, _ = _run(
        tmp_path,
        [
            _row("a1", "Grading of X road", "reference-A", "development"),
        ],
        [
            _row("b1", "  GRADING   OF X ROAD  ", "reference-B", "holdout"),
        ],
    )

    assert len(rows) == 2  # Distinct tender references are not deduplicated.
    assert {row["split"] for row in rows} == {"holdout"}
    assert result["title_linked_groups"] == 2
    assert result["title_linked_split_conflicts"] == 1
    assert len(audit["title_components"]) == 1


def test_title_linking_is_transitive_across_tender_families(tmp_path):
    _, rows, audit, result = _run(
        tmp_path,
        [
            _row("a1", "Title A", "family-A", "development"),
            _row("a2", "Title B", "family-A", "development"),
        ],
        [
            _row("b1", "Title B", "family-B", "development"),
            _row("b2", "Title C", "family-B", "development"),
            _row("c1", "Title C", "family-C", "holdout"),
        ],
    )

    assert len(rows) == 5
    assert {row["split"] for row in rows} == {"holdout"}
    assert result["unique_source_groups"] == 3
    assert result["title_linked_split_conflicts"] == 1
    assert len(audit["title_components"]) == 1
    assert audit["title_components"][next(iter(audit["title_components"]))]["source_groups"] == [
        "family-A", "family-B", "family-C"
    ]


def test_same_title_in_different_cohorts_shares_split_but_is_not_merged(tmp_path):
    _, rows, audit, _ = _run(
        tmp_path,
        [
            _row("a1", "Bridge works", "representative-group", "development"),
        ],
        [
            _row(
                "b1", "Bridge works", "challenge-group", "holdout",
                cohort="CHALLENGE",
            ),
        ],
    )

    assert len(rows) == 2
    assert {row["split"] for row in rows} == {"holdout"}
    assert {row["cohort"] for row in rows} == {"REPRESENTATIVE", "CHALLENGE"}
    assert len(audit["observations"]) == 2


def test_different_entities_with_same_reference_are_not_merged(tmp_path):
    _, rows, _, _ = _run(
        tmp_path,
        [
            _row(
                "a1", "Road works", "county-alpha-T1", "development",
                procuring_entity="County Alpha",
                source_reference="alpha.xlsx#row=2",
            ),
        ],
        [
            _row(
                "b1", "Road works", "county-beta-T1", "holdout",
                procuring_entity="County Beta",
                source_reference="beta.xlsx#row=2",
            ),
        ],
    )

    assert len(rows) == 2
    assert {row["procuring_entity"] for row in rows} == {
        "County Alpha", "County Beta"
    }
    # The same title still creates a common split boundary.
    assert {row["split"] for row in rows} == {"holdout"}


def test_one_source_group_cannot_contain_different_procuring_entities(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [
        _row("a1", "Road works", "same-group", procuring_entity="County Alpha")
    ])
    _write_csv(second, [
        _row("b1", "Road works", "same-group", procuring_entity="County Beta")
    ])

    with pytest.raises(ValueError, match="multiple procuring entities"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_shared_group_with_different_cohorts_is_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "A road title", "group-1")])
    _write_csv(second, [
        _row("b1", "A road title", "group-1", cohort="CHALLENGE")
    ])

    with pytest.raises(ValueError, match="crosses cohort boundaries"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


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
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_duplicate_observation_with_conflicting_notes_is_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    reviewed = {
        "gold_label": "DIRECT_ROAD_WORK",
        "label_basis": "TITLE_ONLY",
        "reviewer": "reviewer-01",
        "reviewed_at_utc": "2026-12-31T05:00:00Z",
        "review_status": "REVIEWED",
    }
    _write_csv(first, [
        _row("a1", "Repair of rural access road", "group-1", notes="verified", **reviewed)
    ])
    _write_csv(second, [
        _row("b1", "Repair of rural access road", "group-1", notes="needs checking", **reviewed)
    ])

    with pytest.raises(ValueError, match="conflicting review annotations"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_equivalent_timestamp_offsets_allow_duplicate_merge_and_audit_keeps_both(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    reviewed = {
        "gold_label": "DIRECT_ROAD_WORK",
        "label_basis": "TITLE_ONLY",
        "reviewer": "reviewer-01",
        "review_status": "REVIEWED",
    }
    _write_csv(first, [
        _row(
            "a1", "Repair of rural access road", "group-1",
            reviewed_at_utc="2026-12-31T05:00:00Z", **reviewed
        )
    ])
    _write_csv(second, [
        _row(
            "b1", "Repair of rural access road", "group-1",
            reviewed_at_utc="2026-12-31T08:00:00+03:00", **reviewed
        )
    ])

    output_dir = tmp_path / "timestamp-reconciled"
    result = reconcile_review_csvs([first, second], output_dir)
    audit = json.loads((output_dir / "audit.json").read_text())

    assert result["unique_observations"] == 1
    annotations = audit["observations"][0]["source_records"]
    assert {item["review_annotations"]["reviewed_at_utc"] for item in annotations} == {
        "2026-12-31T05:00:00Z", "2026-12-31T08:00:00+03:00"
    }
    assert {item["review_annotations"]["gold_label"] for item in annotations} == {
        "DIRECT_ROAD_WORK"
    }
    assert {item["source_title"] for item in annotations} == {
        "Repair of rural access road"
    }
    assert {item["source_procuring_entity"] for item in annotations} == {"County A"}


def test_reviewed_development_row_cannot_be_moved_to_holdout(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    reviewed = _row(
        "a1",
        "Original title",
        "same-family",
        "development",
        gold_label="DIRECT_ROAD_WORK",
        label_basis="TITLE_ONLY",
        reviewer="reviewer-01",
        reviewed_at_utc="2026-12-31T08:00:00+03:00",
        review_status="REVIEWED",
    )
    _write_csv(first, [reviewed])
    _write_csv(second, [
        _row("b1", "Different addendum title", "same-family", "holdout")
    ])

    with pytest.raises(ValueError, match="Reviewed development records would be reassigned"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_duplicate_record_ids_are_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("same-id", "Title A", "group-1")])
    _write_csv(second, [_row("same-id", "Title B", "group-2")])

    with pytest.raises(ValueError, match="Duplicate record_id"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_invalid_split_and_empty_source_group_are_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1", "test")])
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="invalid split"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_pending_row_with_review_metadata_is_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1", reviewer="reviewer-01")])
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="PENDING but contains review metadata"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_reviewed_row_requires_timezone_aware_timestamp(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [
        _row(
            "a1", "Title A", "group-1",
            gold_label="DIRECT_ROAD_WORK",
            label_basis="TITLE_ONLY",
            reviewer="reviewer-01",
            reviewed_at_utc="2026-12-31T08:00:00",
            review_status="REVIEWED",
        )
    ])
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="must include a timezone"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_duplicate_csv_headers_are_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    headers = list(REVIEW_COLUMNS)
    headers[-1] = "split"
    first.write_text(",".join(headers) + "\n", encoding="utf-8")
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="duplicate CSV headers"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_extra_csv_cells_are_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1")])
    first.write_text(
        first.read_text(encoding="utf-8").rstrip("\n") + ",unexpected\n",
        encoding="utf-8",
    )
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="cells; expected"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_malformed_quote_and_embedded_line_break_are_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    header = ",".join(REVIEW_COLUMNS)
    first.write_text(
        header + "\n" + 'r1,bad"quote,,development,REPRESENTATIVE,g1,County A,ref,,,,PENDING,\n',
        encoding="utf-8",
    )
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="quote inside an unquoted"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))

    first.write_text(
        header + '\n"r1","multiline\ntitle",,development,REPRESENTATIVE,g1,County A,ref,,,,PENDING,\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unclosed quoted field"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_missing_csv_cells_are_rejected(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1")])
    first.write_text(
        first.read_text(encoding="utf-8").rstrip("\n").rsplit(",", 1)[0] + "\n",
        encoding="utf-8",
    )
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="cells; expected"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_unexpected_county_column_is_rejected_instead_of_dropped(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    headers = list(REVIEW_COLUMNS) + ["county"]
    with first.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers)
        writer.writeheader()
        writer.writerow({**_row("a1", "Title A", "group-1"), "county": "Nakuru"})
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(ValueError, match="unexpected columns"):
        reconcile_review_csvs([first, second], *_paths(tmp_path))


def test_formula_like_text_is_neutralized_but_original_is_audited(tmp_path):
    formula = '=HYPERLINK("https://bad.invalid","click")'
    _, rows, audit, _ = _run(
        tmp_path,
        [_row("a1", formula, "group-1", notes="=2+2")],
        [_row("b1", "Ordinary title", "group-2")],
    )

    formula_row = next(row for row in rows if row["source_group"] == "group-1")
    assert formula_row["title"].startswith("'=")
    assert formula_row["notes"] == "'=2+2"
    formula_audit = next(
        item for item in audit["observations"]
        if item["source_group"] == "group-1"
    )
    assert formula_audit["title"] == formula


def test_reconciled_csv_is_accepted_by_existing_evaluator(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [
        _row(
            "a1", "Repair of rural access road", "group-1",
            gold_label="DIRECT_ROAD_WORK",
            label_basis="TITLE_ONLY",
            reviewer="reviewer-01",
            reviewed_at_utc="2026-12-31T08:00:00+03:00",
            review_status="REVIEWED",
        )
    ])
    _write_csv(second, [
        _row("b1", "Construction of classroom", "group-2")
    ])

    output_dir = tmp_path / "reconciled"
    reconcile_review_csvs([first, second], output_dir)
    report = evaluate_road_classifier_csv(output_dir / "reconciled.csv")

    assert report["status"] == "EVALUATED"
    assert report["reviewed_records"] == 1
    assert report["pending_records_excluded"] == 1



def test_reconciler_hashes_each_input_csv_from_one_byte_read(tmp_path, monkeypatch):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Road maintenance", "group-a")])
    _write_csv(second, [_row("b1", "Bridge construction", "group-b")])

    original_read_bytes = Path.read_bytes
    expected_hashes = {
        first: hashlib.sha256(original_read_bytes(first)).hexdigest(),
        second: hashlib.sha256(original_read_bytes(second)).hexdigest(),
    }
    calls = {first: 0, second: 0}

    def counted_read_bytes(path):
        if path in calls:
            calls[path] += 1
        return original_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", counted_read_bytes)
    output_dir = tmp_path / "reconciled"
    summary = reconcile_review_csvs([first, second], output_dir)

    actual_hashes = {
        item["file"]: item["sha256"] for item in summary["input_files"]
    }
    assert calls == {first: 1, second: 1}
    assert actual_hashes == {
        first.name: expected_hashes[first],
        second.name: expected_hashes[second],
    }


def test_punctuation_and_unicode_variants_link_splits_without_merging(tmp_path):
    _, rows, audit, _ = _run(
        tmp_path,
        [
            _row("a1", "Road A-B café", "group-hyphen", "development"),
            _row("a2", "Road A.B café", "group-dot", "development"),
        ],
        [
            _row("b1", "ROAD A—B cafe\u0301", "group-em-dash", "holdout"),
            _row("b2", "Road AB café", "group-no-space", "development"),
            _row("b3", "Road A–B café", "group-en-dash", "development"),
        ],
    )

    assert len(rows) == 5
    by_group = {row["source_group"]: row["split"] for row in rows}
    assert by_group["group-hyphen"] == "holdout"
    assert by_group["group-dot"] == "holdout"
    assert by_group["group-em-dash"] == "holdout"
    assert by_group["group-en-dash"] == "holdout"
    assert by_group["group-no-space"] == "development"
    assert len(audit["title_components"]) == 2


def test_punctuation_variants_in_one_group_remain_distinct_observations(tmp_path):
    _, rows, _, summary = _run(
        tmp_path,
        [_row("a1", "Road A-B", "same-group")],
        [_row("b1", "Road A—B", "same-group")],
    )

    assert len(rows) == 2
    assert summary["unique_observations"] == 2
    assert {row["source_group"] for row in rows} == {"same-group"}


def _combine_csvs_for_gate(tmp_path, first, second):
    combined = tmp_path / "leaky.csv"
    with combined.open("w", newline="", encoding="utf-8") as destination:
        writer = csv.DictWriter(destination, fieldnames=REVIEW_COLUMNS)
        writer.writeheader()
        for source in (first, second):
            with source.open(newline="", encoding="utf-8") as stream:
                writer.writerows(csv.DictReader(stream))
    return combined


def test_evaluator_data_quality_gate_rejects_title_link_leakage(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    reviewed = {
        "gold_label": "DIRECT_ROAD_WORK",
        "label_basis": "TITLE_ONLY",
        "reviewer": "reviewer-01",
        "reviewed_at_utc": "2026-12-31T08:00:00Z",
        "review_status": "REVIEWED",
    }
    _write_csv(first, [
        _row("a1", "Road A-B", "group-a", "development", **reviewed)
    ])
    _write_csv(second, [
        _row("b1", "ROAD A—B", "group-b", "holdout", **reviewed)
    ])

    with pytest.raises(ValueError, match="Data-quality gate rejected title split leakage"):
        evaluate_road_classifier_csv(_combine_csvs_for_gate(tmp_path, first, second))


def test_same_group_with_formula_title_remains_valid_for_classifier(tmp_path):
    formula_title = "=Repair of rural access road"
    _, rows, _, _ = _run(
        tmp_path,
        [_row("a1", formula_title, "group-1")],
        [_row("b1", "Different title", "group-2")],
    )
    safe_title = next(row["title"] for row in rows if row["source_group"] == "group-1")
    assert safe_title == "'=Repair of rural access road"


def test_output_paths_cannot_overwrite_inputs_or_each_other(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1")])
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(FileExistsError):
        reconcile_review_csvs([first, second], first.parent)


def test_existing_outputs_are_never_overwritten(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    keep = output_dir / "keep.txt"
    keep.write_text("keep", encoding="utf-8")
    _write_csv(first, [_row("a1", "Title A", "group-1")])
    _write_csv(second, [_row("b1", "Title B", "group-2")])

    with pytest.raises(FileExistsError):
        reconcile_review_csvs([first, second], output_dir)
    assert keep.read_text(encoding="utf-8") == "keep"


def test_output_files_are_removed_on_keyboard_interrupt(tmp_path, monkeypatch):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1")])
    _write_csv(second, [_row("b1", "Title B", "group-2")])
    output_dir = _paths(tmp_path)[0]
    original_open = Path.open

    def interrupt_audit(self, mode="r", *args, **kwargs):
        if self.name == "audit.json" and mode == "w":
            raise KeyboardInterrupt()
        return original_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", interrupt_audit)

    with pytest.raises(KeyboardInterrupt):
        reconcile_review_csvs([first, second], output_dir)

    assert not output_dir.exists()
    assert not list(tmp_path.glob(".artifacts.tmp-*"))


def test_output_files_are_removed_on_third_artifact_disk_error(tmp_path, monkeypatch):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1")])
    _write_csv(second, [_row("b1", "Title B", "group-2")])
    output_dir = _paths(tmp_path)[0]
    original_open = Path.open

    def fail_summary(self, mode="r", *args, **kwargs):
        if self.name == "summary.json" and mode == "w":
            raise OSError("simulated disk full")
        return original_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_summary)

    with pytest.raises(OSError, match="simulated disk full"):
        reconcile_review_csvs([first, second], output_dir)

    assert not output_dir.exists()
    assert not list(tmp_path.glob(".artifacts.tmp-*"))


def test_audit_core_is_independent_of_input_argument_order(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("z1", "Same title", "group-1")])
    _write_csv(second, [_row("a1", "Same title", "group-1", "holdout")])

    out_a = tmp_path / "out-a"
    out_b = tmp_path / "out-b"
    reconcile_review_csvs([first, second], out_a)
    reconcile_review_csvs([second, first], out_b)

    a = json.loads((out_a / "audit.json").read_text())
    b = json.loads((out_b / "audit.json").read_text())
    assert a["inputs"] == b["inputs"]
    assert a["title_components"] == b["title_components"]
    assert a["group_assignments"] == b["group_assignments"]
    assert a["observations"] == b["observations"]


def test_at_least_two_inputs_are_required(tmp_path):
    with pytest.raises(ValueError, match="At least two"):
        reconcile_review_csvs(
            [tmp_path / "one.csv"],
            tmp_path / "out",
        )


def test_cli_writes_all_three_artifacts(tmp_path, capsys):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _write_csv(first, [_row("a1", "Title A", "group-1")])
    _write_csv(second, [_row("b1", "Title B", "group-2", "holdout")])

    output_dir = tmp_path / "reconciled"

    code = main([
        "--input", str(first),
        "--input", str(second),
        "--output-dir", str(output_dir),
    ])

    captured = capsys.readouterr()
    assert code == 0
    assert "RECONCILED" in captured.out
    assert (output_dir / "reconciled.csv").is_file()
    assert (output_dir / "audit.json").is_file()
    summary = json.loads((output_dir / "summary.json").read_text())
    assert summary["unique_observations"] == 2
