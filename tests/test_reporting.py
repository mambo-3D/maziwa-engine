"""Tests for read-only, provenance-aware tender search."""
import sqlite3
import pytest

from maziwa.ingestion.sqlite_store import save_sightings
from maziwa.reporting.search import search_tenders


def _record(ref, title, entity, row, category="Works", close_at="2027-01-15"):
    return {
        "tender_ref": ref,
        "title": title,
        "Pe": entity,
        "Procurement Method": "Open Tender",
        "Procurement Category": category,
        "published_at": "2026-12-20",
        "close_at": close_at,
        "addendum_added": "No",
        "source_row": row,
    }


def _database(path):
    save_sightings(
        records=[
            _record("TEST/ROAD/001", "Grading of access road", "Example County", 2),
            _record("TEST/WATER/002", "Water tank supply", "Sample Municipality", 3, "Goods"),
        ],
        database_path=path,
        source_file="fictional.xlsx",
        source_sha256="a" * 64,
        source_size_bytes=2048,
        acquisition_key="test-acquisition",
    )


def _save_amendment(database, *, close_at, source_sha256, acquisition_key):
    """Store a later immutable observation of the same fictional tender."""
    return save_sightings(
        records=[
            _record(
                "TEST/ROAD/AMENDED-001",
                "Grading and improvement of access road",
                "Example County",
                2,
                close_at=close_at,
            )
        ],
        database_path=database,
        source_file=f"{acquisition_key}.xlsx",
        source_sha256=source_sha256,
        source_size_bytes=2048,
        acquisition_key=acquisition_key,
    )


def test_search_returns_matching_record_with_evidence_provenance(tmp_path):
    database = tmp_path / "maziwa.db"
    _database(database)

    results = search_tenders(database, query="access road")

    assert len(results) == 1
    assert results[0]["tender_ref"] == "TEST/ROAD/001"
    assert results[0]["source_sha256"] == "a" * 64
    assert results[0]["source_size_bytes"] == 2048
    assert results[0]["acquisition_count"] == 1
    assert results[0]["is_latest"] == 1
    assert results[0]["deadline_changed"] == 0


def test_search_filters_by_entity_category_and_deadline(tmp_path):
    database = tmp_path / "maziwa.db"
    _database(database)

    results = search_tenders(
        database,
        procuring_entity="example county",
        procurement_category="Works",
        close_before="2027-01-15",
    )

    assert [item["tender_ref"] for item in results] == ["TEST/ROAD/001"]


def test_close_before_includes_timestamps_on_the_requested_date(tmp_path):
    """A date-only cutoff includes records with a time on that calendar date."""
    database = tmp_path / "maziwa.db"
    save_sightings(
        records=[
            _record(
                "SAME-DAY/001",
                "Road resurfacing",
                "Example County",
                2,
                close_at="2027-01-15 16:00:00",
            ),
            _record(
                "EARLIER/001",
                "Road maintenance",
                "Example County",
                3,
                close_at="2027-01-14",
            ),
            _record(
                "NEXT-DAY/001",
                "Road construction",
                "Example County",
                4,
                close_at="2027-01-16 08:00:00",
            ),
        ],
        database_path=database,
        source_file="closing-dates.xlsx",
        source_sha256="9" * 64,
        source_size_bytes=2048,
        acquisition_key="closing-date-test",
    )

    results = search_tenders(database, close_before="2027-01-15")

    assert {item["tender_ref"] for item in results} == {
        "SAME-DAY/001",
        "EARLIER/001",
    }


def test_search_shows_latest_amended_deadline_and_flags_change(tmp_path):
    """Default search hides stale versions but exposes the previous deadline."""
    database = tmp_path / "maziwa.db"
    _save_amendment(
        database,
        close_at="2027-01-15",
        source_sha256="b" * 64,
        acquisition_key="original-publication",
    )
    _save_amendment(
        database,
        close_at="2027-01-22",
        source_sha256="c" * 64,
        acquisition_key="later-amendment",
    )

    results = search_tenders(database, query="TEST/ROAD/AMENDED-001")

    assert len(results) == 1
    assert results[0]["close_at"] == "2027-01-22"
    assert results[0]["previous_close_at"] == "2027-01-15"
    assert results[0]["deadline_changed"] == 1
    assert results[0]["is_latest"] == 1


def test_search_can_return_complete_immutable_observation_history(tmp_path):
    database = tmp_path / "maziwa.db"
    _save_amendment(
        database,
        close_at="2027-01-15",
        source_sha256="d" * 64,
        acquisition_key="history-original",
    )
    _save_amendment(
        database,
        close_at="2027-01-22",
        source_sha256="e" * 64,
        acquisition_key="history-amended",
    )

    results = search_tenders(
        database,
        query="TEST/ROAD/AMENDED-001",
        include_history=True,
    )

    assert len(results) == 2
    latest = [item for item in results if item["is_latest"] == 1]
    earlier = [item for item in results if item["is_latest"] == 0]

    assert len(latest) == 1
    assert len(earlier) == 1
    assert earlier[0]["deadline_changed"] == 0
    assert latest[0]["deadline_changed"] == 1
    assert latest[0]["previous_close_at"] == earlier[0]["close_at"]


def test_same_reference_from_different_entities_is_not_collapsed(tmp_path):
    database = tmp_path / "maziwa.db"
    save_sightings(
        records=[
            _record("SHARED/REF/001", "Road work in County A", "County A", 2),
            _record("SHARED/REF/001", "Road work in County B", "County B", 3),
        ],
        database_path=database,
        source_file="two-counties.xlsx",
        source_sha256="f" * 64,
        source_size_bytes=2048,
        acquisition_key="two-entities",
    )

    results = search_tenders(database, query="SHARED/REF/001")

    assert len(results) == 2
    assert {item["procuring_entity"] for item in results} == {
        "County A",
        "County B",
    }


def test_search_is_read_only(tmp_path):
    database = tmp_path / "maziwa.db"
    _database(database)

    before = database.read_bytes()
    search_tenders(database, query="TEST")
    after = database.read_bytes()

    assert after == before


@pytest.mark.parametrize("kwargs", [
    {"limit": 0},
    {"limit": 501},
    {"limit": True},
    {"offset": -1},
    {"include_history": 1},
])
def test_search_rejects_invalid_pagination(tmp_path, kwargs):
    database = tmp_path / "maziwa.db"
    _database(database)

    with pytest.raises(ValueError):
        search_tenders(database, **kwargs)


def test_search_rejects_non_v3_database(tmp_path):
    database = tmp_path / "legacy.db"
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA user_version = 0")
    connection.close()

    with pytest.raises(RuntimeError, match="requires V3"):
        search_tenders(database)
