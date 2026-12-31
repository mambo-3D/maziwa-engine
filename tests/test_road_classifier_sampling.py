"""Tests for sampling a review set before title classification."""

import csv
import hashlib
from pathlib import Path

import pytest
from openpyxl import Workbook

from maziwa.evaluation.sampling import prepare_review_sample


def _make_workbook(path, rows=None):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Tenders"
    sheet.append(["tender_ref", "title", "Pe", "Procurement Category"])
    for row in rows or [
        ["REF-001", "Repair of rural access road", "County A", "Works"],
        ["REF-001", "Repair of rural access road — addendum", "County A", "Works"],
        ["REF-002", "Construction of classroom", "County B", "Works"],
        ["REF-003", "Supply of office furniture", "County C", "Goods"],
        ["REF-004", "Bridge construction", "County D", "Works"],
    ]:
        sheet.append(row)
    workbook.save(path)
    workbook.close()


def _read(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def test_sampler_groups_by_entity_and_reference_and_keeps_works_only(tmp_path):
    source = tmp_path / "source.xlsx"
    output = tmp_path / "review.csv"
    _make_workbook(source)

    result = prepare_review_sample(
        source,
        output,
        sample_groups=10,
        holdout_fraction=0.34,
        seed=7,
    )
    rows = _read(output)

    assert result["available_groups"] == 3
    assert result["selected_groups"] == 3
    assert result["sampled_rows"] == 4
    assert all(row["cohort"] == "REPRESENTATIVE" for row in rows)
    assert all(row["review_status"] == "PENDING" for row in rows)
    assert all(row["gold_label"] == "" for row in rows)
    assert {row["procuring_entity"] for row in rows} == {"County A", "County B", "County D"}

    grouped_splits = {}
    for row in rows:
        grouped_splits.setdefault(row["source_group"], set()).add(row["split"])
    assert all(len(splits) == 1 for splits in grouped_splits.values())

    group_counts = {}
    for row in rows:
        group_counts[row["source_group"]] = group_counts.get(row["source_group"], 0) + 1
    assert sorted(group_counts.values()) == [1, 1, 2]


def test_same_reference_under_different_entities_gets_different_groups(tmp_path):
    source = tmp_path / "same-ref.xlsx"
    output = tmp_path / "review.csv"
    _make_workbook(source, [
        ["T/1", "Road works", "County Alpha", "Works"],
        ["T/1", "Road works", "County Beta", "Works"],
    ])

    result = prepare_review_sample(source, output, sample_groups=10, seed=4)
    rows = _read(output)

    assert result["available_groups"] == 2
    assert len({row["source_group"] for row in rows}) == 2
    assert {row["procuring_entity"] for row in rows} == {
        "County Alpha", "County Beta"
    }


def test_blank_references_are_isolated_by_workbook_fingerprint(tmp_path):
    first_source = tmp_path / "first.xlsx"
    second_source = tmp_path / "second.xlsx"
    first_output = tmp_path / "first.csv"
    second_output = tmp_path / "second.csv"

    _make_workbook(first_source, [[None, "Road works", "County A", "Works"]])
    _make_workbook(second_source, [[None, "Road works", "County A", "Works"],
                                   ["EXTRA", "Different row", "County B", "Works"]])

    first_result = prepare_review_sample(first_source, first_output, sample_groups=10)
    second_result = prepare_review_sample(second_source, second_output, sample_groups=10)

    first_group = _read(first_output)[0]["source_group"]
    second_group = _read(second_output)[0]["source_group"]

    assert first_result["source_sha256"] != second_result["source_sha256"]
    assert first_group != second_group


def test_missing_entity_also_forces_source_scoped_group_ids(tmp_path):
    first_source = tmp_path / "first.xlsx"
    second_source = tmp_path / "second.xlsx"
    first_output = tmp_path / "first.csv"
    second_output = tmp_path / "second.csv"

    _make_workbook(first_source, [["T/9", "Road works", None, "Works"]])
    _make_workbook(second_source, [["T/9", "Road works", None, "Works"],
                                   ["EXTRA", "Different row", "County B", "Works"]])

    first_result = prepare_review_sample(first_source, first_output, sample_groups=10)
    second_result = prepare_review_sample(second_source, second_output, sample_groups=10)

    assert first_result["source_sha256"] != second_result["source_sha256"]
    assert _read(first_output)[0]["source_group"] != _read(second_output)[0]["source_group"]


def test_sampler_is_reproducible_with_same_seed(tmp_path):
    source = tmp_path / "source.xlsx"
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _make_workbook(source)

    prepare_review_sample(source, first, sample_groups=2, seed=17)
    prepare_review_sample(source, second, sample_groups=2, seed=17)

    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")



def test_sampler_hashes_and_parses_one_workbook_byte_snapshot(tmp_path, monkeypatch):
    source = tmp_path / "source.xlsx"
    output = tmp_path / "review.csv"
    _make_workbook(source)
    original_read_bytes = Path.read_bytes
    expected_hash = hashlib.sha256(original_read_bytes(source)).hexdigest()
    calls = {"count": 0}

    def counted_read_bytes(path):
        if path == source:
            calls["count"] += 1
        return original_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", counted_read_bytes)
    result = prepare_review_sample(source, output, sample_groups=10, seed=9)

    assert calls["count"] == 1
    assert result["source_sha256"] == expected_hash


def test_sampler_refuses_to_overwrite_output(tmp_path):
    source = tmp_path / "source.xlsx"
    output = tmp_path / "review.csv"
    _make_workbook(source)
    output.write_text("keep", encoding="utf-8")

    with pytest.raises(FileExistsError):
        prepare_review_sample(source, output)


def test_sampler_rejects_invalid_sample_size_and_fraction(tmp_path):
    source = tmp_path / "source.xlsx"
    _make_workbook(source)

    with pytest.raises(ValueError, match="sample_groups"):
        prepare_review_sample(source, tmp_path / "bad.csv", sample_groups=0)

    with pytest.raises(ValueError, match="holdout_fraction"):
        prepare_review_sample(source, tmp_path / "bad2.csv", holdout_fraction=0.5)
