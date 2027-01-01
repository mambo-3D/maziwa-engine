"""Tests for read-only, provenance-aware tender search."""
import sqlite3
import pytest

from maziwa.ingestion.sqlite_store import save_sightings
from maziwa.reporting.search import search_open_tenders, search_tenders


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
        source_url="https://example.invalid/official-notice.xlsx",
        source_retrieved_at_utc="2026-12-20T10:00:00+00:00",
        source_terms_url="https://example.invalid/terms",
    )


def _save_amendment(
    database, *, close_at, source_sha256, acquisition_key,
    source_published_at_utc=None,
):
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
        source_published_at_utc=source_published_at_utc,
    )


def test_search_returns_matching_record_with_evidence_provenance(tmp_path):
    database = tmp_path / "maziwa.db"
    _database(database)
    results = search_tenders(database, query="access road")

    assert len(results) == 1
    assert results[0]["tender_ref"] == "TEST/ROAD/001"
    assert results[0]["source_sha256"] == "a" * 64
    assert results[0]["source_size_bytes"] == 2048
    assert results[0]["source_file"] == "fictional.xlsx"
    assert results[0]["source_url"] == "https://example.invalid/official-notice.xlsx"
    assert results[0]["source_row"] == 2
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
            _record("SAME-DAY/001", "Road resurfacing", "Example County", 2,
                    close_at="2027-01-15 16:00:00"),
            _record("EARLIER/001", "Road maintenance", "Example County", 3,
                    close_at="2027-01-14"),
            _record("NEXT-DAY/001", "Road construction", "Example County", 4,
                    close_at="2027-01-16 08:00:00"),
        ],
        database_path=database,
        source_file="closing-dates.xlsx",
        source_sha256="9" * 64,
        source_size_bytes=2048,
        acquisition_key="closing-date-test",
    )
    results = search_tenders(database, close_before="2027-01-15")
    assert {item["tender_ref"] for item in results} == {
        "SAME-DAY/001", "EARLIER/001"
    }


def test_search_shows_latest_amended_deadline_and_flags_change(tmp_path):
    database = tmp_path / "maziwa.db"
    _save_amendment(
        database, close_at="2027-01-15",
        source_sha256="b" * 64, acquisition_key="original-publication",
        source_published_at_utc="2026-12-20T08:00:00+00:00",
    )
    _save_amendment(
        database, close_at="2027-01-22",
        source_sha256="c" * 64, acquisition_key="later-amendment",
        source_published_at_utc="2026-12-22T08:00:00+00:00",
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
        database, close_at="2027-01-15",
        source_sha256="d" * 64, acquisition_key="history-original",
        source_published_at_utc="2026-12-20T08:00:00+00:00",
    )
    _save_amendment(
        database, close_at="2027-01-22",
        source_sha256="e" * 64, acquisition_key="history-amended",
        source_published_at_utc="2026-12-22T08:00:00+00:00",
    )
    results = search_tenders(
        database, query="TEST/ROAD/AMENDED-001", include_history=True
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
        "County A", "County B"
    }


def test_open_tender_search_applies_expiry_filter_before_limit(tmp_path):
    """Sixty expired rows must not push the only open tender out of the report."""
    database = tmp_path / "maziwa.db"
    records = [
        _record(
            f"EXPIRED/{number:03d}",
            f"Road maintenance contract {number}",
            "Example County",
            number + 2,
            close_at="2026-12-31",
        )
        for number in range(60)
    ]
    records.append(_record(
        "OPEN/ONLY-001", "Road rehabilitation contract", "Example County",
        62, close_at="2027-01-15"
    ))
    save_sightings(
        records=records,
        database_path=database,
        source_file="sixty-expired-one-open.xlsx",
        source_sha256="7" * 64,
        source_size_bytes=8192,
        acquisition_key="sixty-expired-one-open",
        source_url="https://example.invalid/open-notice.xlsx",
    )
    results = search_open_tenders(database, as_of="2027-01-15", limit=50)

    assert len(results) == 1
    assert results[0]["tender_ref"] == "OPEN/ONLY-001"
    assert results[0]["tender_status"] == "OPEN"
    assert results[0]["source_file"] == "sixty-expired-one-open.xlsx"
    assert results[0]["source_url"] == "https://example.invalid/open-notice.xlsx"
    assert results[0]["source_row"] == 62


def test_open_tender_search_labels_unknown_dates_separately(tmp_path):
    database = tmp_path / "maziwa.db"
    save_sightings(
        records=[
            _record("OPEN/001", "Road maintenance", "County A", 2,
                    close_at="2027-01-16"),
            _record("UNKNOWN/NULL", "Bridge works", "County A", 3, close_at=None),
            _record("UNKNOWN/FORMAT", "Gravelling works", "County A", 4,
                    close_at="20/01/2027"),
            _record("EXPIRED/001", "Old road works", "County A", 5,
                    close_at="2027-01-14"),
        ],
        database_path=database,
        source_file="mixed-deadlines.xlsx",
        source_sha256="8" * 64,
        source_size_bytes=4096,
        acquisition_key="mixed-deadlines",
    )
    results = search_open_tenders(database, as_of="2027-01-15")
    assert [item["tender_ref"] for item in results] == [
        "OPEN/001", "UNKNOWN/FORMAT", "UNKNOWN/NULL"
    ]
    assert [item["tender_status"] for item in results] == [
        "OPEN", "UNKNOWN", "UNKNOWN"
    ]


@pytest.mark.parametrize("as_of", ["15/01/2027", "2027-1-15", "not-a-date"])
def test_open_tender_search_rejects_non_iso_as_of_dates(tmp_path, as_of):
    database = tmp_path / "maziwa.db"
    _database(database)
    with pytest.raises(ValueError, match="as_of"):
        search_open_tenders(database, as_of=as_of)



def test_search_marks_evidence_not_checked_when_root_is_omitted(tmp_path):
    database = tmp_path / "maziwa.db"
    _database(database)

    result = search_tenders(database, query="TEST/ROAD/001")[0]

    assert result["evidence_integrity_status"] == "NOT_CHECKED"
    assert result["human_review_required"] is True


def test_search_detects_corrupt_evidence_before_reporting(tmp_path):
    import hashlib

    database = tmp_path / "maziwa.db"
    content = b"source evidence for report verification"
    digest = hashlib.sha256(content).hexdigest()
    evidence_root = tmp_path / "evidence"
    object_path = (
        evidence_root / "sha256" / digest[:2] / digest[2:4] / digest
    )
    object_path.parent.mkdir(parents=True)
    object_path.write_bytes(b"tampered source evidence")

    save_sightings(
        records=[
            _record("VERIFY/001", "Road works", "Example County", 2)
        ],
        database_path=database,
        source_file="source.xlsx",
        source_sha256=digest,
        source_size_bytes=len(content),
        acquisition_key="verification-test",
    )

    result = search_tenders(
        database,
        query="VERIFY/001",
        evidence_root=evidence_root,
    )[0]

    assert result["evidence_integrity_status"] == "CORRUPT"
    assert result["human_review_required"] is True


def test_search_is_read_only(tmp_path):
    database = tmp_path / "maziwa.db"
    _database(database)
    before = database.read_bytes()
    search_tenders(database, query="TEST")
    assert database.read_bytes() == before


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


def test_search_rejects_non_v6_database(tmp_path):
    database = tmp_path / "legacy.db"
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA user_version = 0")
    connection.close()
    with pytest.raises(RuntimeError, match="requires V6"):
        search_tenders(database)



def test_search_refuses_historically_tampered_records(tmp_path):
    database = tmp_path / "maziwa.db"
    _database(database)

    # Simulate a privileged edit after bypassing the normal update guard.
    connection = sqlite3.connect(database)
    try:
        connection.execute("DROP TRIGGER tender_sightings_no_update")
        connection.execute(
            "UPDATE tender_sightings SET title = ? WHERE tender_ref = ?",
            ("Altered historical record", "TEST/ROAD/001"),
        )
        connection.commit()
    finally:
        connection.close()

    # A report must not present the altered row as trustworthy intelligence.
    with pytest.raises(RuntimeError, match="record integrity verification failed"):
        search_tenders(database, query="access road")
