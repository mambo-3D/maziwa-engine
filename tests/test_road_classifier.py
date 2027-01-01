"""Regression tests using a small, explicitly synthetic labelled dataset."""

import json
from pathlib import Path

import pytest

from maziwa.ingestion.road_classifier import classify_road_work


FIXTURE = (
    Path(__file__).parent
    / "fixtures"
    / "road_classification_cases.json"
)
LABELLED_CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize(
    "case",
    LABELLED_CASES,
    ids=[case["title"] for case in LABELLED_CASES],
)
def test_labelled_road_classification_cases(case):
    assessment = classify_road_work(case["title"])

    assert assessment.category.value == case["expected"]
    assert assessment.reason


def test_empty_and_missing_titles_are_not_candidates():
    assert classify_road_work("").category.value == "NOT_ROAD_WORK"
    assert classify_road_work(None).category.value == "NOT_ROAD_WORK"


def test_rd_abbreviation_and_gravelling_spelling_are_supported():
    assert (
        classify_road_work("Gravelling of Rd. 14").category.value
        == "DIRECT_ROAD_WORK"
    )
    assert (
        classify_road_work("Graveling of Road 14").category.value
        == "DIRECT_ROAD_WORK"
    )


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Upgrading of Mombasa Road", "DIRECT_ROAD_WORK"),
        (
            "UPGRADING TO BITUMEN STANDARD OF TETU ROAD",
            "DIRECT_ROAD_WORK",
        ),
        ("Upgraded Mombasa Road", "DIRECT_ROAD_WORK"),
        ("Construction of classroom near main road", "NOT_ROAD_WORK"),
    ],
)
def test_upgrade_verb_forms_and_long_road_titles(title, expected):
    """Recognize the real 'upgrading' spelling without broadening location matches."""
    assert classify_road_work(title).category.value == expected
