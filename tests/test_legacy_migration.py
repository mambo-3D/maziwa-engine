import hashlib
import sqlite3

import pytest

import maziwa.ingestion.legacy_migration as legacy_migration
from maziwa.ingestion.legacy_migration import migrate_legacy_database
from maziwa.ingestion.sqlite_store import (
    create_sighting_tables,
    save_sightings,
)


LEGACY_SCHEMA = """
CREATE TABLE tender_candidates (
    tender_ref TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    procuring_entity TEXT,
    procurement_method TEXT,
    procurement_category TEXT,
    published_at TEXT,
    close_at TEXT,
    addendum_added TEXT,
    source_file TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    source_row INTEGER NOT NULL,
    source_url TEXT,
    ingested_at_utc TEXT NOT NULL,
    review_status TEXT NOT NULL
)
"""


def make_legacy_database(tmp_path, *, evidence=True):
    """Create a disposable V0 database and its matching evidence file."""

    database = tmp_path / "legacy.db"
    evidence_root = tmp_path / "evidence"

    # Prepare the original evidence bytes and their SHA-256 fingerprint.
    content = b"original legacy tender workbook"
    digest = hashlib.sha256(content).hexdigest()

    # Build the content-addressed evidence path.
    evidence_path = (
        evidence_root / "sha256" / digest[:2] / digest[2:4] / digest
    )

    # Create the evidence file when the test requires valid evidence.
    if evidence:
        evidence_path.parent.mkdir(parents=True)
        evidence_path.write_bytes(content)

    # Create the original V0 legacy table.
    connection = sqlite3.connect(database)
    connection.execute(LEGACY_SCHEMA)

    # Insert one representative historical tender record.
    connection.execute(
        """
        INSERT INTO tender_candidates VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        (
            "TEST/001",
            "Test road construction tender",
            "Example County",
            "Open Tender",
            "Works",
            "2026-12-18 00:00:00",
            "2026-12-28 10:00:00",
            0,
            "legacy.xlsx",
            digest,
            7,
            None,
            "2026-12-24T13:11:23+00:00",
            "unreviewed",
        ),
    )

    # Persist and close the disposable database.
    connection.commit()
    connection.close()

    return database, evidence_root


def test_normal_schema_initialization_rejects_legacy_database(tmp_path):
    """Normal V3 initialization must not silently upgrade a V0 database."""

    database, _ = make_legacy_database(tmp_path)

    # Open the disposable legacy database.
    connection = sqlite3.connect(database)

    # Normal schema initialization must use the dedicated migration path.
    with pytest.raises(RuntimeError, match="Legacy database detected"):
        create_sighting_tables(connection)

    # The rejected operation must leave the database at V0.
    assert connection.execute(
        "PRAGMA user_version"
    ).fetchone()[0] == 0

    connection.close()


def test_legacy_migration_preserves_records_and_metadata(tmp_path):
    """Migration must preserve the full representative legacy record."""

    database, evidence_root = make_legacy_database(tmp_path)

    # Run the migration against the disposable V0 database.
    result = migrate_legacy_database(database, evidence_root)

    # Verify the migration summary.
    assert result["schema_version"] == 6
    assert result["legacy_records_preserved"] == 1
    assert result["sources_migrated"] == 1
    assert result["acquisitions_reconstructed"] == 1
    assert result["sightings_migrated"] == 1
    assert result["links_created"] == 1
    assert result["legacy_metadata_preserved"] == 1
    assert result["integrity_check"] == "ok"

    # Inspect the migrated database.
    connection = sqlite3.connect(database)

    # Confirm that the original legacy record remains present.
    assert connection.execute(
        "SELECT COUNT(*) FROM tender_candidates"
    ).fetchone()[0] == 1

    # Confirm that the legacy addendum value was preserved as text.
    assert connection.execute(
        "SELECT addendum_added FROM tender_sightings"
    ).fetchone()[0] == "0"

    # Confirm that the original review status was preserved.
    assert connection.execute(
        "SELECT legacy_review_status FROM legacy_sighting_metadata"
    ).fetchone()[0] == "unreviewed"

    # Unknown retrieval time and terms URL must remain NULL.
    assert connection.execute(
        "SELECT source_retrieved_at_utc, source_terms_url "
        "FROM source_acquisitions"
    ).fetchone() == (None, None)

    # Calculate the expected fingerprint from the original evidence bytes.
    evidence_bytes = b"original legacy tender workbook"

    # Calculate the expected SHA-256 digest.
    expected_sha256 = hashlib.sha256(evidence_bytes).hexdigest()

    # Read the migrated sighting together with its related records.
    migrated_record = connection.execute(
        """
        SELECT
            source_files.source_sha256,
            source_files.source_size_bytes,
            source_acquisitions.source_file,
            source_acquisitions.source_url,
            source_acquisitions.source_retrieved_at_utc,
            source_acquisitions.source_terms_url,
            source_acquisitions.ingested_at_utc,
            tender_sightings.source_row,
            tender_sightings.tender_ref,
            tender_sightings.title,
            tender_sightings.procuring_entity,
            tender_sightings.procurement_method,
            tender_sightings.procurement_category,
            tender_sightings.published_at,
            tender_sightings.close_at,
            tender_sightings.addendum_added,
            legacy_sighting_metadata.legacy_table,
            legacy_sighting_metadata.legacy_review_status

        FROM tender_sightings

        JOIN source_files
            ON source_files.source_id = tender_sightings.source_id

        JOIN acquisition_sightings
            ON acquisition_sightings.sighting_id =
               tender_sightings.sighting_id

        JOIN source_acquisitions
            ON source_acquisitions.acquisition_id =
               acquisition_sightings.acquisition_id

        JOIN legacy_sighting_metadata
            ON legacy_sighting_metadata.sighting_id =
               tender_sightings.sighting_id

        WHERE tender_sightings.tender_ref = 'TEST/001'
        """
    ).fetchall()

    # Compare every migrated historical field against the fixture.
    assert migrated_record == [
        (
            expected_sha256,
            len(evidence_bytes),
            "legacy.xlsx",
            None,
            None,
            None,
            "2026-12-24T13:11:23+00:00",
            7,
            "TEST/001",
            "Test road construction tender",
            "Example County",
            "Open Tender",
            "Works",
            "2026-12-18 00:00:00",
            "2026-12-28 10:00:00",
            "0",
            "tender_candidates",
            "unreviewed",
        )
    ]

    connection.close()


def test_missing_evidence_rolls_back_migration(tmp_path):
    """Missing original evidence must prevent the migration."""

    database, evidence_root = make_legacy_database(
        tmp_path,
        evidence=False,
    )

    # Migration must reject the missing evidence file.
    with pytest.raises(FileNotFoundError):
        migrate_legacy_database(database, evidence_root)

    # Inspect the database after the failed migration.
    connection = sqlite3.connect(database)

    # The schema version must remain V0.
    assert connection.execute(
        "PRAGMA user_version"
    ).fetchone()[0] == 0

    # No V3 source table may remain after rollback.
    assert connection.execute(
        """
        SELECT COUNT(*)
        FROM sqlite_master
        WHERE type = 'table'
          AND name = 'source_files'
        """
    ).fetchone()[0] == 0

    # The original legacy record must remain present.
    assert connection.execute(
        "SELECT COUNT(*) FROM tender_candidates"
    ).fetchone()[0] == 1

    connection.close()


@pytest.mark.parametrize(
    "field",
    [
        "procuring_entity",
        "procurement_method",
        "procurement_category",
        "published_at",
        "close_at",
        "addendum_added",
        "source_url",
    ],
)
def test_non_text_optional_field_is_rejected(tmp_path, field):
    """Every optional text field must reject binary values."""

    # Create a disposable V0 database and its matching evidence file.
    database, evidence_root = make_legacy_database(tmp_path)

    # Open the temporary database and store a binary value in the field.
    connection = sqlite3.connect(database)

    # The field name comes from the fixed parameter list above.
    connection.execute(
        f"""
        UPDATE tender_candidates
        SET {field} = ?
        WHERE tender_ref = ?
        """,
        (sqlite3.Binary(b"\xff"), "TEST/001"),
    )

    # Commit the deliberately malformed legacy record.
    connection.commit()
    connection.close()

    # Migration must reject the BLOB instead of copying it into V3.
    with pytest.raises(
        ValueError,
        match=f"{field} must be text or NULL",
    ):
        migrate_legacy_database(database, evidence_root)

    # Reopen the database to confirm the failed migration changed nothing.
    connection = sqlite3.connect(database)

    # The database must still have its original V0 schema version.
    assert connection.execute(
        "PRAGMA user_version"
    ).fetchone()[0] == 0

    # The original malformed value must remain stored as a BLOB.
    assert connection.execute(
        f"""
        SELECT typeof({field})
        FROM tender_candidates
        WHERE tender_ref = 'TEST/001'
        """
    ).fetchone()[0] == "blob"

    connection.close()


def test_failure_after_migration_writes_rolls_back_all_changes(
    tmp_path,
    monkeypatch,
):
    """A failure during final verification must undo all migration writes."""

    database, evidence_root = make_legacy_database(tmp_path)

    # Capture the original V0 record.
    connection = sqlite3.connect(database)

    legacy_before = connection.execute(
        "SELECT * FROM tender_candidates"
    ).fetchall()

    connection.close()

    # These are the V6 tables that migration should create.
    v6_tables = (
        "source_files",
        "source_acquisitions",
        "tender_sightings",
        "acquisition_sightings",
        "legacy_sighting_metadata",
        "deadline_alert_reviews",
        "sighting_evidence_links",
        "record_integrity",
    )

    def fail_after_migration_writes(connection):
        # Prove that migration has already inserted its records.
        counts = {
            table: connection.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()[0]
            for table in v6_tables
        }

        assert counts == {
            "source_files": 1,
            "source_acquisitions": 1,
            "tender_sightings": 1,
            "acquisition_sightings": 1,
            "legacy_sighting_metadata": 1,
            "deadline_alert_reviews": 0,
            "sighting_evidence_links": 0,
            "record_integrity": 6,
        }

        raise RuntimeError(
            "injected failure after migration writes"
        )

    # Replace only the migration module's final verification function.
    monkeypatch.setattr(
        legacy_migration,
        "_verify_storage_schema",
        fail_after_migration_writes,
    )

    # The deliberate failure must escape the migration after its writes.
    with pytest.raises(
        RuntimeError,
        match="injected failure after migration writes",
    ):
        legacy_migration.migrate_legacy_database(
            database,
            evidence_root,
        )

    # Inspect the database after migration has rolled back.
    connection = sqlite3.connect(database)

    # The database must still have its original V0 schema version.
    assert connection.execute(
        "PRAGMA user_version"
    ).fetchone()[0] == 0

    # Confirm that none of the V3 tables survived the rollback.
    existing_tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }

    assert not set(v6_tables).intersection(existing_tables)

    # Confirm that the complete original legacy record is unchanged.
    legacy_after = connection.execute(
        "SELECT * FROM tender_candidates"
    ).fetchall()

    assert legacy_after == legacy_before

    # Confirm that the rolled-back database remains structurally readable.
    assert connection.execute(
        "PRAGMA integrity_check"
    ).fetchone()[0] == "ok"

    connection.close()


def test_second_migration_is_rejected(tmp_path):
    """A database that is already V6 must reject another V0 migration."""

    database, evidence_root = make_legacy_database(tmp_path)

    # Perform the first migration successfully.
    migrate_legacy_database(database, evidence_root)

    # Capture the complete V3 state before attempting the rejected retry.
    connection = sqlite3.connect(database)
    tables = (
        "source_files",
        "source_acquisitions",
        "tender_sightings",
        "acquisition_sightings",
        "legacy_sighting_metadata",
    )
    counts_before = {
        table: connection.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]
        for table in tables
    }
    legacy_before = connection.execute(
        "SELECT * FROM tender_candidates"
    ).fetchall()
    connection.close()

    # A second migration must be rejected because the database is no longer V0.
    with pytest.raises(RuntimeError, match="requires a V0 database"):
        migrate_legacy_database(database, evidence_root)

    # The rejected retry must not alter any V3 or legacy records.
    connection = sqlite3.connect(database)
    counts_after = {
        table: connection.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]
        for table in tables
    }
    legacy_after = connection.execute(
        "SELECT * FROM tender_candidates"
    ).fetchall()
    assert counts_after == counts_before
    assert legacy_after == legacy_before
    assert connection.execute(
        "PRAGMA integrity_check"
    ).fetchone()[0] == "ok"
    connection.close()


def test_ingestion_succeeds_after_legacy_migration(tmp_path):
    """A migrated V6 database must accept new sightings."""

    database, evidence_root = make_legacy_database(tmp_path)

    # Capture the original legacy record before migration.
    connection = sqlite3.connect(database)

    legacy_before = connection.execute(
        "SELECT * FROM tender_candidates"
    ).fetchall()

    connection.close()

    # Upgrade the disposable legacy database.
    migrate_legacy_database(database, evidence_root)

    # Import a new source after migration.
    result = save_sightings(
        records=[
            {
                "tender_ref": "NEW/002",
                "title": "New bridge repair tender",
                "Pe": "Example National Agency",
                "Procurement Method": "Open Tender",
                "Procurement Category": "Works",
                "published_at": "2026-12-25",
                "close_at": "2027-01-15 10:00:00",
                "addendum_added": None,
                "source_row": 2,
            }
        ],
        database_path=database,
        source_file="new.xlsx",
        source_sha256="b" * 64,
        source_size_bytes=1234,
        acquisition_key="acq-new-001",
    )

    # Verify the ingestion result tuple.
    assert result == (1, 1, 1, 1, 0)

    # Verify that the legacy records remain untouched.
    connection = sqlite3.connect(database)

    legacy_after = connection.execute(
        "SELECT * FROM tender_candidates"
    ).fetchall()

    assert legacy_after == legacy_before

    # Verify that the schema is still V6.
    assert connection.execute(
        "PRAGMA user_version"
    ).fetchone()[0] == 6

    # Verify both historical and new source files exist.
    assert connection.execute(
        "SELECT COUNT(*) FROM source_files"
    ).fetchone()[0] == 2

    # Verify both historical and new acquisitions exist.
    assert connection.execute(
        "SELECT COUNT(*) FROM source_acquisitions"
    ).fetchone()[0] == 2

    # Verify both historical and new sightings exist.
    assert connection.execute(
        "SELECT COUNT(*) FROM tender_sightings"
    ).fetchone()[0] == 2

    # Verify both historical and new acquisition links exist.
    assert connection.execute(
        "SELECT COUNT(*) FROM acquisition_sightings"
    ).fetchone()[0] == 2

    # Confirm that the new tender title was stored correctly.
    assert connection.execute(
        """
        SELECT title
        FROM tender_sightings
        WHERE tender_ref = 'NEW/002'
        """
    ).fetchone()[0] == "New bridge repair tender"

    connection.close()



def test_modified_evidence_is_rejected_without_database_changes(tmp_path):
    """Evidence with bytes that do not match the legacy hash must be rejected."""

    database, evidence_root = make_legacy_database(tmp_path)

    # Locate the valid evidence object and deliberately alter its bytes.
    connection = sqlite3.connect(database)
    digest = connection.execute(
        "SELECT source_sha256 FROM tender_candidates"
    ).fetchone()[0]
    connection.close()

    evidence_path = (
        evidence_root / "sha256" / digest[:2] / digest[2:4] / digest
    )
    evidence_path.write_bytes(b"tampered evidence bytes")

    # Migration must detect the hash mismatch before creating V3 records.
    with pytest.raises(ValueError, match="Evidence fingerprint mismatch"):
        migrate_legacy_database(database, evidence_root)

    # The original V0 database must remain intact.
    connection = sqlite3.connect(database)
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
    assert connection.execute(
        "SELECT COUNT(*) FROM tender_candidates"
    ).fetchone()[0] == 1
    assert connection.execute(
        """
        SELECT COUNT(*) FROM sqlite_master
        WHERE type = 'table' AND name = 'source_files'
        """
    ).fetchone()[0] == 0
    connection.close()


def test_acquisition_reconstruction_groups_only_matching_metadata(tmp_path):
    """Matching legacy acquisition metadata groups; changed metadata splits."""

    database, evidence_root = make_legacy_database(tmp_path)
    connection = sqlite3.connect(database)

    # Reuse the original evidence hash for four additional historical rows.
    digest = connection.execute(
        "SELECT source_sha256 FROM tender_candidates"
    ).fetchone()[0]
    shared_ingestion_time = "2026-12-24T13:11:23+00:00"

    rows = [
        # Same four-part signature as TEST/001: same acquisition.
        (
            "TEST/002", "Second tender", "Example County", "Open Tender",
            "Works", None, None, None, "legacy.xlsx", digest, 8, None,
            shared_ingestion_time, "unreviewed",
        ),
        # Different ingestion time: separate acquisition.
        (
            "TEST/003", "Third tender", "Example County", "Open Tender",
            "Works", None, None, None, "legacy.xlsx", digest, 9, None,
            "2026-12-25T13:11:23+00:00", "unreviewed",
        ),
        # Different source URL: separate acquisition.
        (
            "TEST/004", "Fourth tender", "Example County", "Open Tender",
            "Works", None, None, None, "legacy.xlsx", digest, 10,
            "https://example.test/source", shared_ingestion_time,
            "unreviewed",
        ),
        # Different filename but identical bytes: separate acquisition,
        # while still reusing the same content-addressed source file.
        (
            "TEST/005", "Fifth tender", "Example County", "Open Tender",
            "Works", None, None, None, "renamed.xlsx", digest, 11, None,
            shared_ingestion_time, "unreviewed",
        ),
    ]

    connection.executemany(
        """
        INSERT INTO tender_candidates VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        rows,
    )
    connection.commit()
    connection.close()

    # Migrate all five historical sightings.
    result = migrate_legacy_database(database, evidence_root)

    assert result["legacy_records_preserved"] == 5
    assert result["sources_migrated"] == 1
    assert result["acquisitions_reconstructed"] == 4
    assert result["sightings_migrated"] == 5
    assert result["links_created"] == 5

    connection = sqlite3.connect(database)

    # Every sighting must have exactly one acquisition link.
    links = connection.execute(
        """
        SELECT tender_sightings.tender_ref,
               acquisition_sightings.acquisition_id
        FROM tender_sightings
        JOIN acquisition_sightings
          ON acquisition_sightings.sighting_id =
             tender_sightings.sighting_id
        ORDER BY tender_sightings.tender_ref
        """
    ).fetchall()
    acquisition_by_ref = dict(links)

    # Identical metadata reconstructs one shared acquisition.
    assert acquisition_by_ref["TEST/001"] == acquisition_by_ref["TEST/002"]

    # Each changed signature dimension creates its own acquisition.
    distinct_acquisitions = {
        acquisition_by_ref[reference]
        for reference in (
            "TEST/001",
            "TEST/003",
            "TEST/004",
            "TEST/005",
        )
    }
    assert len(distinct_acquisitions) == 4

    # Identical bytes are deduplicated independently of acquisition identity.
    assert connection.execute(
        "SELECT COUNT(*) FROM source_files"
    ).fetchone()[0] == 1

    connection.close()
