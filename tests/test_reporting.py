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


def test_search_returns_matching_record_with_evidence_provenance(tmp_path):
    database = tmp_path / "maziwa.db"
    _database(database)

    results = search_tenders(database, query="access road")

    assert len(results) == 1
    assert results[0]["tender_ref"] == "TEST/ROAD/001"
    assert results[0]["source_sha256"] == "a" * 64
    assert results[0]["source_size_bytes"] == 2048
    assert results[0]["acquisition_count"] == 1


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
