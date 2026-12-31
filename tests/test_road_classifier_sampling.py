"""Tests for sampling a review set before title classification."""

import csv

import pytest
from openpyxl import Workbook

from maziwa.evaluation.sampling import prepare_review_sample


def _make_workbook(path):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Tenders"
    sheet.append(["tender_ref", "title", "Pe", "Procurement Category"])
    sheet.append(["REF-001", "Repair of rural access road", "County A", "Works"])
    sheet.append(["REF-001", "Repair of rural access road — addendum", "County Government A", "Works"])
    sheet.append(["REF-002", "Construction of classroom", "County B", "Works"])
    sheet.append(["REF-003", "Supply of office furniture", "County C", "Goods"])
    sheet.append(["REF-004", "Bridge construction", "County D", "Works"])
    workbook.save(path)
    workbook.close()


def test_sampler_selects_only_works_and_keeps_reference_groups_together(tmp_path):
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

    with output.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))

    assert result["available_groups"] == 3
    assert result["selected_groups"] == 3
    assert result["sampled_rows"] == 4
    assert all(row["cohort"] == "REPRESENTATIVE" for row in rows)
    assert all(row["review_status"] == "PENDING" for row in rows)
    assert all(row["gold_label"] == "" for row in rows)

    grouped_splits = {}
    for row in rows:
        grouped_splits.setdefault(row["source_group"], set()).add(row["split"])
    assert all(len(splits) == 1 for splits in grouped_splits.values())

    group_counts = {}
    for row in rows:
        group_counts[row["source_group"]] = group_counts.get(row["source_group"], 0) + 1
    assert sorted(group_counts.values()) == [1, 1, 2]


def test_sampler_is_reproducible_with_same_seed(tmp_path):
    source = tmp_path / "source.xlsx"
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    _make_workbook(source)

    prepare_review_sample(source, first, sample_groups=2, seed=17)
    prepare_review_sample(source, second, sample_groups=2, seed=17)

    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")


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
