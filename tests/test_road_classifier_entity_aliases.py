"""Tests for manual procuring-entity alias candidate reports."""

import json

from openpyxl import Workbook

from maziwa.evaluation.entity_aliases import build_entity_alias_report, main


def _workbook(path, rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Tenders"
    sheet.append(["tender_ref", "title", "Pe", "Procurement Category"])
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    workbook.close()


def test_reports_punctuation_aliases_for_same_reference_without_merging(tmp_path):
    source = tmp_path / "source.xlsx"
    _workbook(source, [
        ["KeRRA/08/1", "Road maintenance", "KeRRA", "Works"],
        ["KeRRA/08/1", "Road maintenance addendum", "KeRRA.", "Works"],
        ["T/1", "Road works", "County Alpha", "Works"],
        ["T/1", "Road works", "County Beta", "Works"],
    ])

    report = build_entity_alias_report([source])

    assert report["status"] == "REVIEW_REQUIRED"
    assert report["candidate_count"] == 1
    candidate = report["candidates"][0]
    assert candidate["normalized_tender_reference"] == "kerra/08/1"
    assert {item["procuring_entity"] for item in candidate["spellings"]} == {
        "KeRRA", "KeRRA."
    }
    assert candidate["manual_decision_required"] is True
    assert report["policy"]["automatic_merging"] == "never"


def test_does_not_infer_semantic_aliases_or_cross_reference_merges(tmp_path):
    source = tmp_path / "source.xlsx"
    _workbook(source, [
        ["T/1", "Road works", "County X", "Works"],
        ["T/1", "Road works", "County Government X", "Works"],
        ["T/2", "Road works", "KeRRA", "Works"],
        ["T/3", "Road works", "KeRRA.", "Works"],
    ])

    report = build_entity_alias_report([source])

    assert report["candidate_count"] == 0
    assert report["status"] == "NO_CANDIDATES_FOUND"


def test_alias_report_cli_writes_new_json_file(tmp_path):
    source = tmp_path / "source.xlsx"
    output = tmp_path / "aliases.json"
    _workbook(source, [
        ["T/1", "Road works", "KeRRA", "Works"],
        ["T/1", "Road works addendum", "KeRRA.", "Works"],
    ])

    assert main(["--source", str(source), "--output", str(output)]) == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["candidate_count"] == 1
    assert payload["status"] == "REVIEW_REQUIRED"
