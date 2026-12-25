
"""
Maziwa Intelligence Engine
SQLite Storage Tests

Purpose:
    Test the new evidence and tender storage architecture.

Tables:
    1. source_files
    2. source_acquisitions
    3. tender_sightings
    4. acquisition_sightings

Important rules:
    - Original evidence must not be changed.
    - Every genuine acquisition gets its own identity.
    - Repeating an acquisition must not duplicate records.
    - Amended tenders must be preserved.
    - Historical records must not be silently modified.
"""

import sqlite3
from datetime import datetime

import pytest

from maziwa.ingestion.sqlite_store import (
    connect_database,
    create_sighting_tables,
    save_sightings,
)


# ---------------------------------------------------------
# TEST DATA
# ---------------------------------------------------------

def make_tender(
    reference="COUNTY/ROAD/001",
    organization="Example County Government",
    deadline=datetime(2026, 12, 28, 10, 0),
    source_row=2,
):
    """Create a fictional tender record for testing."""

    return {
        "tender_ref": reference,
        "title": "Road rehabilitation project",
        "Pe": organization,
        "Procurement Method": "Open Tender",
        "Procurement Category": "Works",
        "published_at": datetime(2026, 12, 18),
        "close_at": deadline,
        "addendum_added": "No",
        "source_row": source_row,
    }


def make_import(database, acquisition_key="acq-001"):
    """Prepare standard arguments for a test import."""

    return {
        "records": [make_tender()],
        "database_path": database,
        "source_file": "original.xlsx",
        "source_sha256": "a" * 64,
        "source_size_bytes": 1000,
        "acquisition_key": acquisition_key,
    }


# ---------------------------------------------------------
# TEST 1: SAVE A SOURCE, ACQUISITION AND SIGHTING
# ---------------------------------------------------------

def test_save_new_source_and_sighting(tmp_path):
    """A new import should create all four related records."""

    database = tmp_path / "test.db"

    result = save_sightings(**make_import(database))

    assert result == (1, 1, 1, 1, 0)

    connection = sqlite3.connect(database)

    try:
        expected_counts = {
            "source_files": 1,
            "source_acquisitions": 1,
            "tender_sightings": 1,
            "acquisition_sightings": 1,
        }

        for table, expected in expected_counts.items():
            actual = connection.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()[0]

            assert actual == expected

    finally:
        connection.close()


# ---------------------------------------------------------
# TEST 2: REPEATING THE SAME ACQUISITION
# ---------------------------------------------------------

def test_same_acquisition_does_not_duplicate(tmp_path):
    """Replaying an acquisition must not create duplicate records."""

    database = tmp_path / "test.db"

    arguments = make_import(database)

    first = save_sightings(**arguments)
    second = save_sightings(**arguments)

    assert first == (1, 1, 1, 1, 0)
    assert second == (0, 0, 0, 0, 1)


# ---------------------------------------------------------
# TEST 3: SAME FILE, NEW ACQUISITION
# ---------------------------------------------------------

def test_same_content_new_acquisition(tmp_path):
    """Two acquisitions of identical bytes share one source file."""

    database = tmp_path / "test.db"

    first = save_sightings(
        **make_import(database, "acq-001")
    )

    second = save_sightings(
        **make_import(database, "acq-002")
    )

    assert first == (1, 1, 1, 1, 0)
    assert second == (0, 1, 0, 1, 1)

    connection = sqlite3.connect(database)

    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM source_files"
        ).fetchone()[0] == 1

        assert connection.execute(
            "SELECT COUNT(*) FROM source_acquisitions"
        ).fetchone()[0] == 2

        assert connection.execute(
            "SELECT COUNT(*) FROM tender_sightings"
        ).fetchone()[0] == 1

        assert connection.execute(
            "SELECT COUNT(*) FROM acquisition_sightings"
        ).fetchone()[0] == 2

    finally:
        connection.close()


# ---------------------------------------------------------
# TEST 4: PRESERVE AMENDED TENDERS
# ---------------------------------------------------------

def test_amended_tender_preserves_both_deadlines(tmp_path):
    """An amended spreadsheet must preserve the old deadline."""

    database = tmp_path / "test.db"

    original = make_tender(
        deadline=datetime(2026, 12, 28, 10, 0)
    )

    amended = make_tender(
        deadline=datetime(2026, 12, 30, 10, 0)
    )

    first = save_sightings(
        records=[original],
        database_path=database,
        source_file="original.xlsx",
        source_sha256="a" * 64,
        source_size_bytes=1000,
        acquisition_key="acq-original",
    )

    second = save_sightings(
        records=[amended],
        database_path=database,
        source_file="amended.xlsx",
        source_sha256="b" * 64,
        source_size_bytes=1100,
        acquisition_key="acq-amended",
    )

    assert first == (1, 1, 1, 1, 0)
    assert second == (1, 1, 1, 1, 0)

    connection = sqlite3.connect(database)

    try:
        deadlines = connection.execute(
            """
            SELECT close_at
            FROM tender_sightings
            ORDER BY sighting_id
            """
        ).fetchall()

        assert deadlines == [
            ("2026-12-28 10:00:00",),
            ("2026-12-30 10:00:00",),
        ]

    finally:
        connection.close()


# ---------------------------------------------------------
# TEST 5: SAME REFERENCE, DIFFERENT ORGANIZATIONS
# ---------------------------------------------------------

def test_same_reference_different_organizations(tmp_path):
    """Different organizations can use the same tender reference."""

    database = tmp_path / "test.db"

    records = [
        make_tender(
            reference="ROAD/001",
            organization="County A",
            source_row=2,
        ),
        make_tender(
            reference="ROAD/001",
            organization="County B",
            source_row=3,
        ),
    ]

    result = save_sightings(
        records=records,
        database_path=database,
        source_file="two-counties.xlsx",
        source_sha256="c" * 64,
        source_size_bytes=2000,
        acquisition_key="acq-counties",
    )

    assert result == (1, 1, 2, 2, 0)

    connection = sqlite3.connect(database)

    try:
        organizations = connection.execute(
            """
            SELECT procuring_entity
            FROM tender_sightings
            ORDER BY source_row
            """
        ).fetchall()

        assert organizations == [
            ("County A",),
            ("County B",),
        ]

    finally:
        connection.close()


# ---------------------------------------------------------
# TEST 6: INVALID IMPORT MUST ROLL BACK
# ---------------------------------------------------------

def test_missing_reference_rolls_back_import(tmp_path):
    """An invalid tender must not leave partial import records."""

    database = tmp_path / "test.db"

    valid = make_tender(source_row=2)

    invalid = make_tender(
        reference="   ",
        source_row=3,
    )

    with pytest.raises(ValueError):
        save_sightings(
            records=[valid, invalid],
            database_path=database,
            source_file="invalid.xlsx",
            source_sha256="d" * 64,
            source_size_bytes=1500,
            acquisition_key="acq-invalid",
        )

    connection = sqlite3.connect(database)

    try:
        for table in (
            "source_files",
            "source_acquisitions",
            "tender_sightings",
            "acquisition_sightings",
        ):
            count = connection.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()[0]

            assert count == 0

    finally:
        connection.close()


# ---------------------------------------------------------
# TEST 7: FOREIGN KEYS MUST PROTECT RELATIONSHIPS
# ---------------------------------------------------------

def test_foreign_keys_are_enforced(tmp_path):
    """Invalid relationships must be rejected by SQLite."""

    database = tmp_path / "test.db"

    connection = connect_database(database)

    try:
        assert connection.execute(
            "PRAGMA foreign_keys"
        ).fetchone()[0] == 1

        create_sighting_tables(connection)

        # A sighting cannot reference a nonexistent source.
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO tender_sightings (
                    source_id,
                    source_row,
                    tender_ref,
                    title
                )
                VALUES (
                    999,
                    2,
                    'COUNTY/ROAD/001',
                    'Road rehabilitation project'
                )
                """
            )

        connection.rollback()

        # An acquisition link cannot reference nonexistent IDs.
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO acquisition_sightings (
                    acquisition_id,
                    sighting_id
                )
                VALUES (999, 999)
                """
            )

        connection.rollback()

    finally:
        connection.close()


# ---------------------------------------------------------
# TEST 8: NORMALIZE EMPTY METADATA
# ---------------------------------------------------------

def test_empty_metadata_becomes_null(tmp_path):
    """Whitespace-only optional information becomes SQL NULL."""

    database = tmp_path / "test.db"

    save_sightings(
        records=[make_tender()],
        database_path=database,
        source_file="original.xlsx",
        source_sha256="e" * 64,
        source_size_bytes=1000,
        acquisition_key="acq-empty",
        source_url="   ",
        source_retrieved_at_utc="",
        source_terms_url="  ",
    )

    connection = sqlite3.connect(database)

    try:
        metadata = connection.execute(
            """
            SELECT source_url,
                   source_retrieved_at_utc,
                   source_terms_url
            FROM source_acquisitions
            """
        ).fetchone()

        assert metadata == (None, None, None)

    finally:
        connection.close()


# ---------------------------------------------------------
# TEST 9: REJECT CONFLICTING ACQUISITION METADATA
# ---------------------------------------------------------

def test_conflicting_acquisition_metadata_is_rejected(tmp_path):
    """A repeated acquisition key cannot change its metadata."""

    database = tmp_path / "test.db"

    save_sightings(
        records=[make_tender()],
        database_path=database,
        source_file="original.xlsx",
        source_sha256="f" * 64,
        source_size_bytes=1000,
        acquisition_key="acq-original",
        source_url="https://example.test/original.xlsx",
    )

    with pytest.raises(
        ValueError,
        match="Conflicting acquisition metadata",
    ):
        save_sightings(
            records=[make_tender()],
            database_path=database,
            source_file="original.xlsx",
            source_sha256="f" * 64,
            source_size_bytes=1000,
            acquisition_key="acq-original",
            source_url="https://different.example.test/file.xlsx",
        )

    connection = sqlite3.connect(database)

    try:
        url = connection.execute(
            """
            SELECT source_url
            FROM source_acquisitions
            """
        ).fetchone()[0]

        assert url == "https://example.test/original.xlsx"

    finally:
        connection.close()


# ---------------------------------------------------------
# TEST 10: REJECT CONFLICTING SIGHTING DATA
# ---------------------------------------------------------

def test_conflicting_sighting_data_is_rejected(tmp_path):
    """The same source row cannot silently describe different data."""

    database = tmp_path / "test.db"

    original = make_tender()

    save_sightings(
        records=[original],
        database_path=database,
        source_file="original.xlsx",
        source_sha256="1" * 64,
        source_size_bytes=1000,
        acquisition_key="acq-original",
    )

    changed = make_tender(
        deadline=datetime(2026, 12, 30, 10, 0)
    )

    changed["title"] = "Different road construction project"

    with pytest.raises(
        ValueError,
        match="Conflicting sighting data",
    ):
        save_sightings(
            records=[changed],
            database_path=database,
            source_file="original.xlsx",
            source_sha256="1" * 64,
            source_size_bytes=1000,
            acquisition_key="acq-original",
        )

    connection = sqlite3.connect(database)

    try:
        saved = connection.execute(
            """
            SELECT title, close_at
            FROM tender_sightings
            """
        ).fetchone()

        assert saved == (
            original["title"],
            original["close_at"].isoformat(sep=" "),
        )

    finally:
        connection.close()


# ---------------------------------------------------------
# TEST 11: PROTECT ALL FOUR TABLES
# ---------------------------------------------------------

def test_storage_tables_reject_update_delete_and_replace(tmp_path):
    """Historical data must resist accidental database changes."""

    database = tmp_path / "test.db"

    save_sightings(**make_import(database))

    # Ordinary connection: recursive triggers are not enabled here.
    connection = sqlite3.connect(database)

    try:
        operations = [
            # SOURCE FILES
            """
            UPDATE source_files
            SET source_size_bytes = 999
            WHERE source_id = 1
            """,
            """
            DELETE FROM source_files
            WHERE source_id = 1
            """,
            """
            INSERT OR REPLACE INTO source_files (
                source_id,
                source_sha256,
                source_size_bytes,
                stored_at_utc
            )
            VALUES (
                1,
                printf('%064d', 0),
                999,
                '2026-12-25'
            )
            """,

            # SOURCE ACQUISITIONS
            """
            UPDATE source_acquisitions
            SET source_url = 'https://changed.example'
            WHERE acquisition_id = 1
            """,
            """
            DELETE FROM source_acquisitions
            WHERE acquisition_id = 1
            """,
            """
            INSERT OR REPLACE INTO source_acquisitions (
                acquisition_id,
                acquisition_key,
                source_id,
                source_file,
                ingested_at_utc
            )
            VALUES (
                1,
                'acq-001',
                1,
                'changed.xlsx',
                '2026-12-25'
            )
            """,

            # TENDER SIGHTINGS
            """
            UPDATE tender_sightings
            SET title = 'Changed title'
            WHERE sighting_id = 1
            """,
            """
            DELETE FROM tender_sightings
            WHERE sighting_id = 1
            """,
            """
            INSERT OR REPLACE INTO tender_sightings (
                sighting_id,
                source_id,
                source_row,
                tender_ref,
                title
            )
            VALUES (
                1,
                1,
                2,
                'COUNTY/ROAD/001',
                'Changed title'
            )
            """,

            # ACQUISITION SIGHTINGS
            """
            UPDATE acquisition_sightings
            SET acquisition_id = 999
            WHERE acquisition_id = 1
            """,
            """
            DELETE FROM acquisition_sightings
            WHERE acquisition_id = 1
              AND sighting_id = 1
            """,
            """
            INSERT OR REPLACE INTO acquisition_sightings (
                acquisition_id,
                sighting_id
            )
            VALUES (1, 1)
            """,
        ]

        for statement in operations:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement)

            connection.rollback()

    finally:
        connection.close()


# ---------------------------------------------------------
# TEST 12: REFUSE A DATABASE FROM A NEWER VERSION
# ---------------------------------------------------------

def test_newer_database_version_is_rejected(tmp_path):
    """Older Maziwa code must not alter a newer database schema."""

    database = tmp_path / "test.db"

    connection = connect_database(database)

    try:
        connection.execute("PRAGMA user_version = 999")
        connection.commit()

        with pytest.raises(RuntimeError):
            create_sighting_tables(connection)

        assert connection.execute(
            "PRAGMA user_version"
        ).fetchone()[0] == 999

    finally:
        connection.close()
