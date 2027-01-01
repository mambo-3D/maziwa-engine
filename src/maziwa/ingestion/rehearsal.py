"""
Maziwa Intelligence Engine
Disposable Legacy Migration Rehearsal

Create a SQLite-consistent backup of a V0 database, migrate only that copy,
and verify that the source database remains logically unchanged.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from maziwa.ingestion.legacy_migration import migrate_legacy_database


def _read_legacy_snapshot(database_path: Path) -> tuple[int, list[tuple]]:
    """Read the schema version and legacy rows without opening for writes."""

    uri = database_path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)

    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        exists = connection.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'tender_candidates'
            """
        ).fetchone()

        if not exists:
            raise RuntimeError("Source database has no tender_candidates table.")

        rows = connection.execute(
            "SELECT * FROM tender_candidates ORDER BY tender_ref, source_row"
        ).fetchall()

        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"Source database integrity check failed: {integrity}")

        return version, rows
    finally:
        connection.close()


def _table_counts(database_path: Path) -> dict[str, int]:
    """Return row counts for all migrated V6 tables."""

    connection = sqlite3.connect(database_path)
    try:
        names = (
            "source_files",
            "source_acquisitions",
            "tender_sightings",
            "acquisition_sightings",
            "legacy_sighting_metadata",
            "deadline_alert_reviews",
            "sighting_evidence_links",
            "record_integrity",
        )
        return {
            name: connection.execute(
                f"SELECT COUNT(*) FROM {name}"
            ).fetchone()[0]
            for name in names
        }
    finally:
        connection.close()


def rehearse_legacy_migration(
    database_path: Path,
    evidence_root: Path,
    work_dir: Path,
) -> dict:
    """
    Back up a V0 database and rehearse migration against the backup only.

    The destination file is never overwritten. SQLite's backup API is used
    instead of copying the main .db file, so committed WAL contents are included
    in a consistent database snapshot.

    The evidence directory is read-only from the migration's perspective.
    """

    database_path = Path(database_path).expanduser().resolve()
    evidence_root = Path(evidence_root).expanduser().resolve()
    work_dir = Path(work_dir).expanduser().resolve()

    if not database_path.is_file():
        raise FileNotFoundError(database_path)

    if not evidence_root.is_dir():
        raise FileNotFoundError(f"Evidence directory not found: {evidence_root}")

    source_version, source_rows_before = _read_legacy_snapshot(database_path)
    if source_version != 0:
        raise RuntimeError(
            f"Rehearsal requires a V0 source database; found version {source_version}."
        )

    work_dir.mkdir(parents=True, exist_ok=True)
    rehearsal_path = work_dir / f"{database_path.stem}.rehearsal.sqlite3"

    if rehearsal_path.exists():
        raise FileExistsError(
            f"Refusing to overwrite existing rehearsal database: {rehearsal_path}"
        )

    # Create a transactionally consistent copy, including committed WAL data.
    source_uri = database_path.as_uri() + "?mode=ro"
    source = sqlite3.connect(source_uri, uri=True)
    destination = sqlite3.connect(rehearsal_path)

    try:
        source.backup(destination)
        destination.commit()
    except Exception:
        destination.close()
        source.close()
        rehearsal_path.unlink(missing_ok=True)
        raise
    else:
        destination.close()
        source.close()

    # Confirm that the backup is a V0 database with the same legacy records.
    backup_version, backup_rows = _read_legacy_snapshot(rehearsal_path)
    if backup_version != 0 or backup_rows != source_rows_before:
        rehearsal_path.unlink(missing_ok=True)
        raise RuntimeError("SQLite backup verification failed; migration was not run.")

    # All schema and data writes are confined to the disposable backup.
    migration_summary = migrate_legacy_database(rehearsal_path, evidence_root)

    migrated_version, migrated_legacy_rows = _read_legacy_snapshot(rehearsal_path)
    if migrated_version != 6 or migrated_legacy_rows != source_rows_before:
        raise RuntimeError("Post-migration legacy preservation verification failed.")

    counts_before_retry = _table_counts(rehearsal_path)

    # A second migration must be rejected and must not change the V6 copy.
    try:
        migrate_legacy_database(rehearsal_path, evidence_root)
    except RuntimeError as exc:
        if "requires a V0 database" not in str(exc):
            raise
    else:
        raise RuntimeError("Repeat migration unexpectedly succeeded.")

    counts_after_retry = _table_counts(rehearsal_path)
    if counts_after_retry != counts_before_retry:
        raise RuntimeError("Rejected repeat migration changed V6 table counts.")

    version_after_retry, legacy_after_retry = _read_legacy_snapshot(rehearsal_path)
    if version_after_retry != 6 or legacy_after_retry != source_rows_before:
        raise RuntimeError("Rejected repeat migration changed the V6 database.")

    # Re-open the original source and compare its logical contents.
    source_version_after, source_rows_after = _read_legacy_snapshot(database_path)
    if source_version_after != 0 or source_rows_after != source_rows_before:
        raise RuntimeError("Original source database changed during rehearsal.")

    return {
        "source_database": str(database_path),
        "source_schema_version": source_version_after,
        "source_legacy_rows_unchanged": len(source_rows_after),
        "rehearsal_database": str(rehearsal_path),
        "rehearsal_schema_version": version_after_retry,
        "migration": migration_summary,
        "v6_table_counts": counts_after_retry,
        "repeat_migration": "rejected_without_changes",
        "source_database_unchanged": True,
    }
