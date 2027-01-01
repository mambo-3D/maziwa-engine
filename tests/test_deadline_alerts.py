"""V6 chronology ordering and persistent deadline-alert review tests."""

import csv
import io
import sqlite3

import pytest

from maziwa.ingestion.sqlite_store import (
    STORAGE_SCHEMA_VERSION,
    create_sighting_tables,
    save_sightings,
)
from maziwa.reporting.csv_export import write_tender_report
from maziwa.reporting.deadline_reviews import record_deadline_alert_review
from maziwa.reporting.search import search_open_tenders, search_tenders
from maziwa.preservation.record_integrity import verify_record_integrity


def _record(deadline, row=2, *, published_at="2026-12-20"):
    return {
        "tender_ref": "TEST/CHRONOLOGY/001",
        "title": "Road rehabilitation works",
        "Pe": "Example County",
        "Procurement Method": "Open Tender",
        "Procurement Category": "Works",
        "published_at": published_at,
        "close_at": deadline,
        "addendum_added": "No",
        "source_row": row,
    }


def _save(
    database,
    *,
    deadline,
    source_sha256,
    acquisition_key,
    source_published_at_utc,
    source_retrieved_at_utc=None,
    source_file=None,
):
    return save_sightings(
        records=[_record(deadline)],
        database_path=database,
        source_file=source_file or f"{acquisition_key}.xlsx",
        source_sha256=source_sha256,
        source_size_bytes=2048,
        acquisition_key=acquisition_key,
        source_published_at_utc=source_published_at_utc,
        source_retrieved_at_utc=source_retrieved_at_utc,
    )


def test_older_source_imported_later_does_not_become_latest(tmp_path):
    """Source publication chronology wins over later download/import time."""
    database = tmp_path / "maziwa.db"

    # Newer official publication arrives first.
    _save(
        database,
        deadline="2027-02-01",
        source_sha256="b" * 64,
        acquisition_key="new-publication",
        source_published_at_utc="2027-01-20T08:00:00+00:00",
        source_retrieved_at_utc="2027-01-20T09:00:00+00:00",
    )

    # An archived older version is imported later but retains its own
    # publication timestamp. Its later retrieval time must not supersede it.
    _save(
        database,
        deadline="2027-01-15",
        source_sha256="a" * 64,
        acquisition_key="late-import-of-old-file",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
        source_retrieved_at_utc="2027-01-25T12:00:00+00:00",
    )

    results = search_tenders(database, query="TEST/CHRONOLOGY/001")

    assert len(results) == 1
    assert results[0]["close_at"] == "2027-02-01"
    assert results[0]["chronology_status"] == "ORDERED"
    assert results[0]["chronology_basis"] == "SOURCE_PUBLICATION"
    assert results[0]["deadline_changed"] == 1
    assert results[0]["deadline_alert_pending"] is True
    assert results[0]["chronology_basis_confidence"] == "HIGH"


def test_deadline_alert_stays_pending_until_reviewed(tmp_path):
    database = tmp_path / "maziwa.db"

    _save(
        database,
        deadline="2027-01-15",
        source_sha256="c" * 64,
        acquisition_key="deadline-original",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
    )
    _save(
        database,
        deadline="2027-01-22",
        source_sha256="d" * 64,
        acquisition_key="deadline-amended",
        source_published_at_utc="2027-01-20T08:00:00+00:00",
    )

    first = search_tenders(database, query="TEST/CHRONOLOGY/001")[0]
    event_key = first["deadline_alert_event_key"]

    assert event_key
    assert first["deadline_alert_pending"] is True
    assert first["deadline_alert_review_status"] is None

    # Re-acquiring the exact same bytes creates another acquisition link,
    # not a new sighting or a new deadline event.
    _save(
        database,
        deadline="2027-01-22",
        source_sha256="d" * 64,
        acquisition_key="same-amendment-retrieved-again",
        source_published_at_utc="2027-01-20T08:00:00+00:00",
        source_retrieved_at_utc="2027-01-27T10:00:00+00:00",
    )
    repeated = search_tenders(database, query="TEST/CHRONOLOGY/001")[0]

    assert repeated["deadline_alert_event_key"] == event_key
    assert repeated["deadline_alert_pending"] is True

    review_id = record_deadline_alert_review(
        database,
        event_key=event_key,
        review_status="acknowledged",
        reviewer="reviewer-01",
        review_note="Checked against the preserved source publication.",
    )
    assert review_id == 1

    acknowledged = search_tenders(database, query="TEST/CHRONOLOGY/001")[0]
    assert acknowledged["deadline_alert_pending"] is False
    assert acknowledged["deadline_alert_review_status"] == "acknowledged"
    assert acknowledged["deadline_alert_reviewer"] == "reviewer-01"

    # A genuinely new deadline event has a different identity and is pending.
    _save(
        database,
        deadline="2027-02-05",
        source_sha256="e" * 64,
        acquisition_key="second-deadline-change",
        source_published_at_utc="2027-01-28T08:00:00+00:00",
    )
    changed_again = search_tenders(database, query="TEST/CHRONOLOGY/001")[0]

    assert changed_again["deadline_alert_event_key"] != event_key
    assert changed_again["deadline_alert_pending"] is True

    # Reopening the current event appends a new review decision.
    current_event_key = changed_again["deadline_alert_event_key"]
    record_deadline_alert_review(
        database,
        event_key=current_event_key,
        review_status="reopened",
        reviewer="reviewer-02",
        review_note="Further verification required.",
    )
    reopened = search_tenders(database, query="TEST/CHRONOLOGY/001")[0]
    assert reopened["deadline_alert_pending"] is True
    assert reopened["deadline_alert_review_status"] == "reopened"


def test_ambiguous_chronology_returns_all_competing_rows_without_latest(tmp_path):
    database = tmp_path / "maziwa.db"

    # One older observation plus two conflicting rows with the same
    # publication timestamp. The tie makes the whole chronology unresolved.
    _save(
        database,
        deadline="2027-01-13",
        source_sha256="e" * 64,
        acquisition_key="older-observation",
        source_published_at_utc="2027-01-08T08:00:00+00:00",
    )
    _save(
        database,
        deadline="2027-01-15",
        source_sha256="f" * 64,
        acquisition_key="same-publication-one",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
    )
    _save(
        database,
        deadline="2027-01-22",
        source_sha256="0" * 64,
        acquisition_key="same-publication-two",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
    )

    results = search_tenders(database, query="TEST/CHRONOLOGY/001")

    assert len(results) == 3
    assert {row["chronology_status"] for row in results} == {"AMBIGUOUS"}
    assert {row["latest_status"] for row in results} == {"UNRESOLVED"}
    assert all(row["is_latest"] is None for row in results)
    assert all(row["deadline_changed"] == 0 for row in results)
    assert all(row["deadline_alert_event_key"] is None for row in results)
    assert all(row["deadline_alert_pending"] is False for row in results)


def test_open_report_keeps_expired_competitor_visible_when_deadlines_conflict(tmp_path):
    database = tmp_path / "maziwa.db"

    _save(
        database,
        deadline="2027-01-14",
        source_sha256="1" * 64,
        acquisition_key="conflicting-expired-copy",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
    )
    _save(
        database,
        deadline="2027-01-25",
        source_sha256="2" * 64,
        acquisition_key="conflicting-open-copy",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
    )

    results = search_open_tenders(
        database,
        as_of="2027-01-15",
        query="TEST/CHRONOLOGY/001",
    )

    assert len(results) == 2
    assert {row["tender_status"] for row in results} == {"OPEN", "EXPIRED"}
    assert {row["chronology_status"] for row in results} == {"AMBIGUOUS"}
    assert {row["latest_status"] for row in results} == {"UNRESOLVED"}
    assert all(row["is_latest"] is None for row in results)


def test_mixed_timestamp_bases_return_all_rows_as_unresolved(tmp_path):
    database = tmp_path / "maziwa.db"

    _save(
        database,
        deadline="2027-01-15",
        source_sha256="3" * 64,
        acquisition_key="publication-basis",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
    )
    _save(
        database,
        deadline="2027-01-22",
        source_sha256="4" * 64,
        acquisition_key="retrieval-basis",
        source_published_at_utc=None,
        source_retrieved_at_utc="2027-01-12T08:00:00+00:00",
    )

    results = search_tenders(database, query="TEST/CHRONOLOGY/001")

    assert len(results) == 2
    assert {row["chronology_status"] for row in results} == {"MIXED_BASIS"}
    assert {row["latest_status"] for row in results} == {"UNRESOLVED"}
    assert all(row["is_latest"] is None for row in results)
    assert all(row["deadline_changed"] == 0 for row in results)
    assert all(row["deadline_alert_event_key"] is None for row in results)


def test_review_log_is_append_only_and_rejects_invalid_input(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(
        database,
        deadline="2027-01-15",
        source_sha256="1" * 64,
        acquisition_key="review-original",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
    )
    _save(
        database,
        deadline="2027-01-22",
        source_sha256="2" * 64,
        acquisition_key="review-amendment",
        source_published_at_utc="2027-01-20T08:00:00+00:00",
    )

    result = search_tenders(database, query="TEST/CHRONOLOGY/001")[0]
    event_key = result["deadline_alert_event_key"]
    assert event_key

    with pytest.raises(ValueError, match="event_key"):
        record_deadline_alert_review(
            database,
            event_key="not-a-hash",
            review_status="acknowledged",
            reviewer="reviewer",
        )

    record_deadline_alert_review(
        database,
        event_key=event_key,
        review_status="acknowledged",
        reviewer="reviewer",
    )

    connection = sqlite3.connect(database)
    try:
        for statement in (
            "UPDATE deadline_alert_reviews SET reviewer = 'changed' WHERE event_key = ?",
            "DELETE FROM deadline_alert_reviews WHERE event_key = ?",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement, (event_key,))
            connection.rollback()
    finally:
        connection.close()


def test_v3_database_upgrades_to_v4_without_losing_evidence(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(
        database,
        deadline="2027-01-15",
        source_sha256="3" * 64,
        acquisition_key="before-upgrade",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
    )

    connection = sqlite3.connect(database)
    try:
        before_hashes = connection.execute(
            "SELECT source_sha256 FROM source_files"
        ).fetchall()
        before_sightings = connection.execute(
            "SELECT tender_ref, close_at, source_row FROM tender_sightings"
        ).fetchall()

        ledger_triggers = connection.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type='trigger' AND name LIKE 'record_integrity_%'
            """
        ).fetchall()
        for (trigger_name,) in ledger_triggers:
            connection.execute(f'DROP TRIGGER "{trigger_name}"')
        connection.execute("DROP TABLE record_integrity")
        for trigger_name in (
            "sighting_evidence_links_no_update",
            "sighting_evidence_links_no_delete",
            "sighting_evidence_links_no_replace",
        ):
            connection.execute(f'DROP TRIGGER "{trigger_name}"')
        connection.execute("DROP TABLE sighting_evidence_links")
        connection.execute("DROP TABLE deadline_alert_reviews")
        connection.execute(
            "ALTER TABLE source_acquisitions DROP COLUMN source_published_at_utc"
        )
        connection.execute("PRAGMA user_version = 3")
        connection.commit()

        create_sighting_tables(connection)

        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert connection.execute(
            "SELECT source_sha256 FROM source_files"
        ).fetchall() == before_hashes
        assert connection.execute(
            "SELECT tender_ref, close_at, source_row FROM tender_sightings"
        ).fetchall() == before_sightings
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert STORAGE_SCHEMA_VERSION == 6
    finally:
        connection.close()



def test_unresolved_conflicting_deadlines_require_human_review_and_csv_flag(tmp_path):
    database = tmp_path / "maziwa.db"

    # Both observations have the same tender publication date and no
    # source publication/retrieval timestamps, so their ordering is ambiguous.
    _save(
        database,
        deadline="2027-01-15",
        source_sha256="5" * 64,
        acquisition_key="undated-deadline-one",
        source_published_at_utc=None,
        source_retrieved_at_utc=None,
    )
    _save(
        database,
        deadline="2027-01-22",
        source_sha256="6" * 64,
        acquisition_key="undated-deadline-two",
        source_published_at_utc=None,
        source_retrieved_at_utc=None,
    )

    results = search_tenders(database, query="TEST/CHRONOLOGY/001")

    assert len(results) == 2
    assert {row["chronology_status"] for row in results} == {"AMBIGUOUS"}
    assert all(row["deadline_changed"] == 0 for row in results)
    assert all(row["deadline_alert_pending"] is False for row in results)
    assert all(row["unresolved_deadline_conflict"] is True for row in results)
    assert all(row["human_review_required"] is True for row in results)

    output = io.StringIO()
    write_tender_report(results, output)
    exported = list(csv.DictReader(io.StringIO(output.getvalue())))

    assert len(exported) == 2
    assert all(row["unresolved_deadline_conflict"] == "yes" for row in exported)
    assert all(row["human_review_required"] == "yes" for row in exported)


def test_unresolved_history_with_matching_deadlines_does_not_create_conflict(tmp_path):
    database = tmp_path / "maziwa.db"

    for digest, acquisition_key in (
        ("7" * 64, "same-deadline-one"),
        ("8" * 64, "same-deadline-two"),
    ):
        _save(
            database,
            deadline="2027-01-15",
            source_sha256=digest,
            acquisition_key=acquisition_key,
            source_published_at_utc=None,
            source_retrieved_at_utc=None,
        )

    results = search_tenders(database, query="TEST/CHRONOLOGY/001")

    assert len(results) == 2
    assert {row["chronology_status"] for row in results} == {"AMBIGUOUS"}
    assert all(row["unresolved_deadline_conflict"] is False for row in results)
    # The evidence root was not supplied, so integrity still requires review.
    assert all(row["evidence_integrity_status"] == "NOT_CHECKED" for row in results)
    assert all(row["human_review_required"] is True for row in results)



def test_v2_upgrade_reaches_v6_and_baselines_existing_records(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(
        database,
        deadline="2027-01-15",
        source_sha256="8" * 64,
        acquisition_key="before-v2-upgrade",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
    )

    connection = sqlite3.connect(database)
    try:
        # Reconstruct the V2 shape: four evidence tables and their existing
        # guards, but no V3/V4/V6 additions.
        names = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'"
        ).fetchall()
        for (name,) in names:
            if (
                name.startswith("record_integrity_")
                or name.startswith("deadline_alert_reviews_")
                or name.startswith("legacy_sighting_metadata_")
                or name.startswith("sighting_evidence_links_")
            ):
                connection.execute(f'DROP TRIGGER "{name}"')

        connection.execute("DROP TABLE record_integrity")
        connection.execute("DROP TABLE deadline_alert_reviews")
        connection.execute("DROP TABLE legacy_sighting_metadata")
        connection.execute("DROP TABLE sighting_evidence_links")
        connection.execute(
            "ALTER TABLE source_acquisitions DROP COLUMN source_published_at_utc"
        )
        connection.execute("PRAGMA user_version = 2")
        connection.commit()

        create_sighting_tables(connection)

        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert verify_record_integrity(connection)["ok"] is True
        assert connection.execute(
            "SELECT COUNT(*) FROM tender_sightings"
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_v3_to_v6_upgrade_rolls_back_if_v6_stage_fails(tmp_path):
    database = tmp_path / "maziwa.db"
    _save(
        database,
        deadline="2027-01-15",
        source_sha256="9" * 64,
        acquisition_key="before-failed-v3-upgrade",
        source_published_at_utc="2027-01-10T08:00:00+00:00",
    )

    connection = sqlite3.connect(database)
    try:
        names = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'"
        ).fetchall()
        for (name,) in names:
            if name.startswith("record_integrity_") or name.startswith("deadline_alert_reviews_"):
                connection.execute(f'DROP TRIGGER "{name}"')

        connection.execute("DROP TABLE record_integrity")
        connection.execute("DROP TABLE deadline_alert_reviews")
        for trigger_name in (
            "sighting_evidence_links_no_update",
            "sighting_evidence_links_no_delete",
            "sighting_evidence_links_no_replace",
        ):
            connection.execute(f'DROP TRIGGER "{trigger_name}"')
        connection.execute("DROP TABLE sighting_evidence_links")
        connection.execute(
            "ALTER TABLE source_acquisitions DROP COLUMN source_published_at_utc"
        )
        connection.execute("PRAGMA user_version = 3")

        # This pre-existing conflicting trigger forces V4 -> V6 to fail.
        connection.execute(
            """
            CREATE TRIGGER record_integrity_no_update
            BEFORE UPDATE ON source_files
            BEGIN
                SELECT 1;
            END
            """
        )
        connection.commit()

        with pytest.raises(sqlite3.OperationalError, match="already exists"):
            create_sighting_tables(connection)

        # The outer V3 savepoint must undo its V4 work as well.
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(source_acquisitions)")
        }
        assert "source_published_at_utc" not in columns
        assert connection.execute(
            """
            SELECT COUNT(*) FROM sqlite_master
            WHERE type='table' AND name='deadline_alert_reviews'
            """
        ).fetchone()[0] == 0
        assert connection.execute(
            """
            SELECT COUNT(*) FROM sqlite_master
            WHERE type='table' AND name='record_integrity'
            """
        ).fetchone()[0] == 0
    finally:
        connection.close()
