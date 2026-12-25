"""
Maziwa Intelligence Engine
SQLite Storage Module

Purpose:
    Store original source files, acquisition history,
    and extracted tender observations.

Storage architecture:

    1. source_files
       One record per unique file content.

    2. source_acquisitions
       One record per genuine acquisition event.

    3. tender_sightings
       One record per tender appearance in a source file.

    4. acquisition_sightings
       Links acquisitions to the sightings they produced.

Important principles:

    - Never silently discard an amended tender.
    - Never overwrite historical observations.
    - Repeated acquisitions must be idempotent.
    - Preserve the original source fingerprint.
    - Enable SQLite foreign-key protection.
    - Roll back incomplete imports.
"""

# Import SQLite, which comes with Python.
import sqlite3

# Import date and time tools.
from datetime import date, datetime, timezone

# Import Path for filesystem handling.
from pathlib import Path


# =========================================================
# 1. DATABASE CONNECTION
# =========================================================

def connect_database(database_path: Path) -> sqlite3.Connection:
    """
    Open a Maziwa database connection.

    Every connection must enable foreign keys and
    recursive triggers.
    """

    # Convert the supplied path into a Path object.
    database_path = Path(database_path)

    # Create the parent directory if necessary.
    database_path.parent.mkdir(parents=True, exist_ok=True)

    # Open the SQLite database.
    connection = sqlite3.connect(
        database_path,
        timeout=30,
    )

    # Enable foreign-key enforcement for this connection.
    connection.execute("PRAGMA foreign_keys = ON")

    # Ensure delete triggers also run during REPLACE operations.
    connection.execute("PRAGMA recursive_triggers = ON")

    # Return the configured database connection.
    return connection


# =========================================================
# 2. VALUE CONVERSION
# =========================================================

def convert_value(value):
    """
    Convert Excel values into SQLite-compatible values.
    """

    # Convert datetime objects into ISO-formatted text.
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")

    # Convert date objects into ISO-formatted text.
    if isinstance(value, date):
        return value.isoformat()

    # Convert booleans into SQLite-compatible integers.
    if isinstance(value, bool):
        return int(value)

    # Return other values unchanged.
    return value


# =========================================================
# 3. LEGACY STORAGE
# =========================================================

def save_candidates(
    records: list[dict],
    database_path: Path,
    source_file: str,
    source_sha256: str,
) -> tuple[int, int]:
    """
    LEGACY STORAGE FUNCTION.

    Temporarily retained for compatibility with the original
    import_tenders.py pipeline.

    Do not use this function for the new V2 storage system.

    Returns:
        inserted: New tender records.
        skipped: Existing tender references.
    """

    # Convert the database path.
    database_path = Path(database_path)

    # Create the database directory if necessary.
    database_path.parent.mkdir(parents=True, exist_ok=True)

    # Use the standard Maziwa database connection.
    connection = connect_database(database_path)

    # Initialize counters.
    inserted = 0
    skipped = 0

    try:
        # Create the legacy table if it does not exist.
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tender_candidates (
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
        )

        # Record the current ingestion time.
        ingested_at = datetime.now(timezone.utc).isoformat()

        # Begin the import transaction.
        connection.execute("BEGIN IMMEDIATE")

        # Process every extracted tender.
        for record in records:

            # Read and validate the tender reference.
            tender_ref = record.get("tender_ref")

            if tender_ref is None or not str(tender_ref).strip():
                raise ValueError(
                    "A tender is missing its reference."
                )

            # Prepare the database values.
            values = (
                str(tender_ref).strip(),
                convert_value(record.get("title")),
                convert_value(record.get("Pe")),
                convert_value(record.get("Procurement Method")),
                convert_value(record.get("Procurement Category")),
                convert_value(record.get("published_at")),
                convert_value(record.get("close_at")),
                convert_value(record.get("addendum_added")),
                source_file,
                source_sha256,
                record["source_row"],
                None,
                ingested_at,
                "unreviewed",
            )

            # Insert without overwriting an existing tender.
            cursor = connection.execute(
                """
                INSERT INTO tender_candidates (
                    tender_ref,
                    title,
                    procuring_entity,
                    procurement_method,
                    procurement_category,
                    published_at,
                    close_at,
                    addendum_added,
                    source_file,
                    source_sha256,
                    source_row,
                    source_url,
                    ingested_at_utc,
                    review_status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tender_ref) DO NOTHING
                """,
                values,
            )

            # Count the result.
            if cursor.rowcount == 1:
                inserted += 1
            else:
                skipped += 1

        # Commit the complete import.
        connection.commit()

    except Exception:
        # Undo incomplete database changes.
        connection.rollback()

        # Pass the error to the caller.
        raise

    finally:
        # Always close the connection.
        connection.close()

    return inserted, skipped


# =========================================================
# 4. V2 DATABASE CONFIGURATION
# =========================================================

# Current version of the new database structure.
STORAGE_SCHEMA_VERSION = 2


def _required_text(value, field_name: str) -> str:
    """
    Validate mandatory text.

    Reject None, numbers, empty strings and whitespace.
    """

    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text.")

    cleaned = value.strip()

    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty.")

    return cleaned


def _optional_text(value, field_name: str) -> str | None:
    """
    Normalize optional text.

    None, empty strings and whitespace-only strings
    become SQL NULL.

    Other values must be strings.
    """

    if value is None:
        return None

    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text.")

    cleaned = value.strip()

    return cleaned or None


def _database_text(value) -> str | None:
    """
    Convert an extracted value into clean database text.
    """

    if value is None:
        return None

    converted = convert_value(value)

    if isinstance(converted, str):
        converted = converted.strip()
        return converted or None

    return str(converted)


# =========================================================
# 5. DATABASE SCHEMA VERIFICATION
# =========================================================

def _verify_storage_schema(connection: sqlite3.Connection) -> None:
    """
    Check the expected V2 table columns and protection triggers.

    Do not silently accept an incomplete V2 database.
    """

    # Define the columns required in each table.
    required_columns = {
        "source_files": {
            "source_id",
            "source_sha256",
            "source_size_bytes",
            "stored_at_utc",
        },

        "source_acquisitions": {
            "acquisition_id",
            "acquisition_key",
            "source_id",
            "source_file",
            "source_url",
            "source_retrieved_at_utc",
            "source_terms_url",
            "ingested_at_utc",
        },

        "tender_sightings": {
            "sighting_id",
            "source_id",
            "source_row",
            "tender_ref",
            "title",
            "procuring_entity",
            "procurement_method",
            "procurement_category",
            "published_at",
            "close_at",
            "addendum_added",
        },

        "acquisition_sightings": {
            "acquisition_id",
            "sighting_id",
        },
    }

    # Discover the actual tables in the database.
    actual_tables = {
        row[0]
        for row in connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            """
        ).fetchall()
    }

    # Check each table and its columns.
    for table_name, expected_columns in required_columns.items():

        if table_name not in actual_tables:
            raise RuntimeError(
                f"Storage schema is missing table: {table_name}"
            )

        # Inspect the actual table structure.
        actual_columns = {
            row[1]
            for row in connection.execute(
                f"PRAGMA table_info({table_name})"
            ).fetchall()
        }

        # Find missing columns.
        missing = expected_columns - actual_columns

        if missing:
            raise RuntimeError(
                f"{table_name} is missing columns: "
                f"{sorted(missing)}"
            )

    # Define all expected protection triggers.
    expected_triggers = {
        f"{table}_{action}"
        for table in required_columns
        for action in ("no_update", "no_delete", "no_replace")
    }

    # Also require the relationship validation trigger.
    expected_triggers.add("acquisition_sightings_source_match")

    # Read the existing database triggers.
    actual_triggers = {
        row[0]
        for row in connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'trigger'
            """
        ).fetchall()
    }

    # Find missing protection triggers.
    missing_triggers = expected_triggers - actual_triggers

    if missing_triggers:
        raise RuntimeError(
            f"Storage schema is missing triggers: "
            f"{sorted(missing_triggers)}"
        )


# =========================================================
# 6. CREATE THE FOUR V2 TABLES
# =========================================================

def create_sighting_tables(connection: sqlite3.Connection) -> None:
    """
    Create or verify the V2 storage structure.

    Schema creation and versioning are atomic.

    Existing legacy records are not migrated or deleted here.
    """

    # Read the current database version.
    current_version = connection.execute(
        "PRAGMA user_version"
    ).fetchone()[0]

    # Never allow older code to modify a newer database.
    if current_version > STORAGE_SCHEMA_VERSION:
        raise RuntimeError(
            "Database schema is newer than this application."
        )

    # If the database already claims V2, verify it.
    if current_version == STORAGE_SCHEMA_VERSION:
        _verify_storage_schema(connection)
        return

    # We currently support initialization from version 0 only.
    if current_version != 0:
        raise RuntimeError(
            f"Unsupported database schema version: {current_version}"
        )

    # Start an atomic schema operation.
    connection.execute(
        "SAVEPOINT maziwa_schema_setup"
    )

    try:

        # -------------------------------------------------
        # TABLE 1: SOURCE FILES
        # -------------------------------------------------

        connection.execute(
            """
            CREATE TABLE source_files (

                source_id INTEGER PRIMARY KEY,

                source_sha256 TEXT NOT NULL UNIQUE
                    CHECK(
                        length(source_sha256) = 64
                        AND source_sha256 NOT GLOB '*[^0-9a-f]*'
                    ),

                source_size_bytes INTEGER NOT NULL
                    CHECK(
                        typeof(source_size_bytes) = 'integer'
                        AND source_size_bytes >= 0
                    ),

                stored_at_utc TEXT NOT NULL
            )
            """
        )

        # -------------------------------------------------
        # TABLE 2: SOURCE ACQUISITIONS
        # -------------------------------------------------

        connection.execute(
            """
            CREATE TABLE source_acquisitions (

                acquisition_id INTEGER PRIMARY KEY,

                acquisition_key TEXT NOT NULL UNIQUE
                    CHECK(length(trim(acquisition_key)) > 0),

                source_id INTEGER NOT NULL,

                source_file TEXT NOT NULL
                    CHECK(length(trim(source_file)) > 0),

                source_url TEXT,

                source_retrieved_at_utc TEXT,

                source_terms_url TEXT,

                ingested_at_utc TEXT NOT NULL,

                FOREIGN KEY(source_id)
                    REFERENCES source_files(source_id)
                    ON DELETE RESTRICT
            )
            """
        )

        # -------------------------------------------------
        # TABLE 3: TENDER SIGHTINGS
        # -------------------------------------------------

        connection.execute(
            """
            CREATE TABLE tender_sightings (

                sighting_id INTEGER PRIMARY KEY,

                source_id INTEGER NOT NULL,

                source_row INTEGER NOT NULL
                    CHECK(
                        typeof(source_row) = 'integer'
                        AND source_row > 0
                    ),

                tender_ref TEXT NOT NULL
                    CHECK(length(trim(tender_ref)) > 0),

                title TEXT NOT NULL
                    CHECK(length(trim(title)) > 0),

                procuring_entity TEXT,

                procurement_method TEXT,

                procurement_category TEXT,

                published_at TEXT,

                close_at TEXT,

                addendum_added TEXT,

                FOREIGN KEY(source_id)
                    REFERENCES source_files(source_id)
                    ON DELETE RESTRICT,

                UNIQUE(source_id, source_row)
            )
            """
        )

        # -------------------------------------------------
        # TABLE 4: ACQUISITION-SIGHTING LINKS
        # -------------------------------------------------

        connection.execute(
            """
            CREATE TABLE acquisition_sightings (

                acquisition_id INTEGER NOT NULL,

                sighting_id INTEGER NOT NULL,

                PRIMARY KEY(acquisition_id, sighting_id),

                FOREIGN KEY(acquisition_id)
                    REFERENCES source_acquisitions(acquisition_id)
                    ON DELETE RESTRICT,

                FOREIGN KEY(sighting_id)
                    REFERENCES tender_sightings(sighting_id)
                    ON DELETE RESTRICT
            )
            """
        )

        # -------------------------------------------------
        # IMMUTABILITY TRIGGERS
        # -------------------------------------------------

        # These tables contain historical evidence.
        protected_tables = (
            "source_files",
            "source_acquisitions",
            "tender_sightings",
            "acquisition_sightings",
        )

        for table_name in protected_tables:

            # Prevent UPDATE operations.
            connection.execute(
                f"""
                CREATE TRIGGER {table_name}_no_update

                BEFORE UPDATE ON {table_name}

                BEGIN
                    SELECT RAISE(
                        ABORT,
                        'Historical records cannot be updated'
                    );
                END
                """
            )

            # Prevent DELETE operations.
            connection.execute(
                f"""
                CREATE TRIGGER {table_name}_no_delete

                BEFORE DELETE ON {table_name}

                BEGIN
                    SELECT RAISE(
                        ABORT,
                        'Historical records cannot be deleted'
                    );
                END
                """
            )

        # -------------------------------------------------
        # BLOCK INSERT OR REPLACE
        # -------------------------------------------------

        # A BEFORE INSERT trigger catches conflicts before
        # SQLite can replace the existing historical record.

        connection.execute(
            """
            CREATE TRIGGER source_files_no_replace

            BEFORE INSERT ON source_files

            WHEN
                EXISTS (
                    SELECT 1
                    FROM source_files
                    WHERE source_id = NEW.source_id
                )

                OR EXISTS (
                    SELECT 1
                    FROM source_files
                    WHERE source_sha256 = NEW.source_sha256
                )

            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Source files are append-only'
                );
            END
            """
        )

        connection.execute(
            """
            CREATE TRIGGER source_acquisitions_no_replace

            BEFORE INSERT ON source_acquisitions

            WHEN
                EXISTS (
                    SELECT 1
                    FROM source_acquisitions
                    WHERE acquisition_id = NEW.acquisition_id
                )

                OR EXISTS (
                    SELECT 1
                    FROM source_acquisitions
                    WHERE acquisition_key = NEW.acquisition_key
                )

            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Source acquisitions are append-only'
                );
            END
            """
        )

        connection.execute(
            """
            CREATE TRIGGER tender_sightings_no_replace

            BEFORE INSERT ON tender_sightings

            WHEN
                EXISTS (
                    SELECT 1
                    FROM tender_sightings
                    WHERE sighting_id = NEW.sighting_id
                )

                OR EXISTS (
                    SELECT 1
                    FROM tender_sightings
                    WHERE source_id = NEW.source_id
                    AND source_row = NEW.source_row
                )

            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Tender sightings are append-only'
                );
            END
            """
        )

        connection.execute(
            """
            CREATE TRIGGER acquisition_sightings_no_replace

            BEFORE INSERT ON acquisition_sightings

            WHEN EXISTS (
                SELECT 1
                FROM acquisition_sightings

                WHERE acquisition_id = NEW.acquisition_id
                AND sighting_id = NEW.sighting_id
            )

            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Acquisition relationships are append-only'
                );
            END
            """
        )

        # -------------------------------------------------
        # VERIFY ACQUISITION AND SIGHTING SOURCE MATCH
        # -------------------------------------------------

        connection.execute(
            """
            CREATE TRIGGER acquisition_sightings_source_match

            BEFORE INSERT ON acquisition_sightings

            WHEN NOT EXISTS (

                SELECT 1

                FROM source_acquisitions AS acquisition

                JOIN tender_sightings AS sighting

                  ON acquisition.source_id = sighting.source_id

                WHERE acquisition.acquisition_id = NEW.acquisition_id

                  AND sighting.sighting_id = NEW.sighting_id
            )

            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Acquisition and sighting must reference the same source'
                );
            END
            """
        )

        # -------------------------------------------------
        # SET THE DATABASE VERSION
        # -------------------------------------------------

        # Keep the schema version within the same savepoint.
        connection.execute(
            f"PRAGMA user_version = {STORAGE_SCHEMA_VERSION}"
        )

        # Verify tables and triggers before finishing.
        _verify_storage_schema(connection)

        # Release the savepoint.
        connection.execute(
            "RELEASE SAVEPOINT maziwa_schema_setup"
        )

    except Exception:

        # Undo all incomplete schema operations.
        connection.execute(
            "ROLLBACK TO SAVEPOINT maziwa_schema_setup"
        )

        connection.execute(
            "RELEASE SAVEPOINT maziwa_schema_setup"
        )

        raise


# =========================================================
# 7. NEW V2 SIGHTING STORAGE
# =========================================================

def save_sightings(
    records: list[dict],
    database_path: Path,
    source_file: str,
    source_sha256: str,
    source_size_bytes: int,
    acquisition_key: str,
    source_url: str | None = None,
    source_retrieved_at_utc: str | None = None,
    source_terms_url: str | None = None,
) -> tuple[int, int, int, int, int]:
    """
    Save source content, acquisition history and tender sightings.

    Returns:

        sources_inserted
        acquisitions_inserted
        sightings_inserted
        links_inserted
        sightings_skipped

    Acquisition rules:

        - Same acquisition key = retry of an existing acquisition.
        - New acquisition key = a new acquisition event.
        - Identical content reuses the same source file.
        - Existing sightings are never silently overwritten.
    """

    # -----------------------------------------------------
    # VALIDATE REQUIRED SOURCE INFORMATION
    # -----------------------------------------------------

    source_file = _required_text(
        source_file,
        "Source filename",
    )

    acquisition_key = _required_text(
        acquisition_key,
        "Acquisition key",
    )

    # SHA-256 fingerprints must be strings.
    if not isinstance(source_sha256, str):
        raise ValueError(
            "SHA-256 fingerprint must be text."
        )

    # Normalize the hash to lowercase.
    source_sha256 = source_sha256.lower()

    # Validate the complete SHA-256 fingerprint.
    if (
        len(source_sha256) != 64
        or any(
            character not in "0123456789abcdef"
            for character in source_sha256
        )
    ):
        raise ValueError(
            "Invalid SHA-256 fingerprint."
        )

    # -----------------------------------------------------
    # VALIDATE SOURCE FILE SIZE
    # -----------------------------------------------------

    if (
        isinstance(source_size_bytes, bool)
        or not isinstance(source_size_bytes, int)
        or source_size_bytes < 0
    ):
        raise ValueError(
            "Invalid source file size."
        )

    # -----------------------------------------------------
    # NORMALIZE OPTIONAL PROVENANCE
    # -----------------------------------------------------

    source_url = _optional_text(
        source_url,
        "Source URL",
    )

    source_retrieved_at_utc = _optional_text(
        source_retrieved_at_utc,
        "Source retrieval timestamp",
    )

    source_terms_url = _optional_text(
        source_terms_url,
        "Source terms URL",
    )

    # A retrieval timestamp must be valid ISO-8601
    # and include a timezone.
    if source_retrieved_at_utc is not None:

        try:
            parsed_timestamp = datetime.fromisoformat(
                source_retrieved_at_utc.replace("Z", "+00:00")
            )

        except ValueError as error:
            raise ValueError(
                "Retrieval timestamp must use ISO-8601."
            ) from error

        if (
            parsed_timestamp.tzinfo is None
            or parsed_timestamp.utcoffset() is None
        ):
            raise ValueError(
                "Retrieval timestamp must include a timezone."
            )

    # -----------------------------------------------------
    # OPEN THE DATABASE
    # -----------------------------------------------------

    connection = connect_database(database_path)

    # Initialize the import counters.
    sources_inserted = 0
    acquisitions_inserted = 0
    sightings_inserted = 0
    links_inserted = 0
    sightings_skipped = 0

    try:

        # Ensure the new V2 tables exist and are valid.
        create_sighting_tables(connection)

        # Begin the import as one transaction.
        connection.execute("BEGIN IMMEDIATE")

        # Record the current ingestion timestamp.
        ingested_at = datetime.now(timezone.utc).isoformat()

        # -------------------------------------------------
        # STEP 1: REGISTER OR REUSE THE SOURCE FILE
        # -------------------------------------------------

        existing_source = connection.execute(
            """
            SELECT
                source_id,
                source_size_bytes

            FROM source_files

            WHERE source_sha256 = ?
            """,
            (source_sha256,),
        ).fetchone()

        if existing_source is None:

            # Register a new unique file.
            cursor = connection.execute(
                """
                INSERT INTO source_files (
                    source_sha256,
                    source_size_bytes,
                    stored_at_utc
                )

                VALUES (?, ?, ?)
                """,
                (
                    source_sha256,
                    source_size_bytes,
                    ingested_at,
                ),
            )

            # Remember the newly generated source ID.
            source_id = cursor.lastrowid

            sources_inserted = 1

        else:

            # Reuse the existing source identity.
            source_id, existing_size = existing_source

            # A SHA-256 fingerprint must always identify
            # content of the same size.
            if existing_size != source_size_bytes:
                raise ValueError(
                    "Conflicting source content size."
                )

        # -------------------------------------------------
        # STEP 2: REGISTER OR REUSE THE ACQUISITION
        # -------------------------------------------------

        existing_acquisition = connection.execute(
            """
            SELECT
                acquisition_id,
                source_id,
                source_file,
                source_url,
                source_retrieved_at_utc,
                source_terms_url

            FROM source_acquisitions

            WHERE acquisition_key = ?
            """,
            (acquisition_key,),
        ).fetchone()

        if existing_acquisition is None:

            # This is a new acquisition event.
            cursor = connection.execute(
                """
                INSERT INTO source_acquisitions (
                    acquisition_key,
                    source_id,
                    source_file,
                    source_url,
                    source_retrieved_at_utc,
                    source_terms_url,
                    ingested_at_utc
                )

                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    acquisition_key,
                    source_id,
                    source_file,
                    source_url,
                    source_retrieved_at_utc,
                    source_terms_url,
                    ingested_at,
                ),
            )

            # Save its new identifier.
            acquisition_id = cursor.lastrowid

            acquisitions_inserted = 1

        else:

            # Existing acquisition: inspect its saved identity.
            (
                acquisition_id,
                existing_source_id,
                existing_filename,
                existing_url,
                existing_retrieved_at,
                existing_terms_url,
            ) = existing_acquisition

            # One acquisition key cannot point to different content.
            if existing_source_id != source_id:
                raise ValueError(
                    "Conflicting acquisition metadata: source content."
                )

            # Its original filename cannot silently change.
            if existing_filename != source_file:
                raise ValueError(
                    "Conflicting acquisition metadata: source filename."
                )

            # Compare the original acquisition provenance.
            original_metadata = {
                "source_url": existing_url,
                "source_retrieved_at_utc": existing_retrieved_at,
                "source_terms_url": existing_terms_url,
            }

            incoming_metadata = {
                "source_url": source_url,
                "source_retrieved_at_utc": source_retrieved_at_utc,
                "source_terms_url": source_terms_url,
            }

            for field, incoming_value in incoming_metadata.items():

                # An absent incoming value does not erase history.
                if incoming_value is None:
                    continue

                # A previously recorded acquisition cannot
                # silently change its known metadata.
                if original_metadata[field] != incoming_value:
                    raise ValueError(
                        f"Conflicting acquisition metadata: {field}"
                    )

        # -------------------------------------------------
        # STEP 3: PROCESS THE TENDER SIGHTINGS
        # -------------------------------------------------

        for record in records:

            # Validate the tender reference.
            tender_ref = _required_text(
                record.get("tender_ref"),
                "Tender reference",
            )

            # Validate the tender title.
            title = _required_text(
                record.get("title"),
                "Tender title",
            )

            # Validate the original Excel row.
            source_row = record.get("source_row")

            if (
                isinstance(source_row, bool)
                or not isinstance(source_row, int)
                or source_row < 1
            ):
                raise ValueError(
                    "Invalid source row number."
                )

            # Prepare the extracted tender fields.
            sighting_values = (
                tender_ref,
                title,
                _database_text(record.get("Pe")),
                _database_text(record.get("Procurement Method")),
                _database_text(record.get("Procurement Category")),
                _database_text(record.get("published_at")),
                _database_text(record.get("close_at")),
                _database_text(record.get("addendum_added")),
            )

            # Check whether this exact source row was recorded.
            existing_sighting = connection.execute(
                """
                SELECT
                    sighting_id,
                    tender_ref,
                    title,
                    procuring_entity,
                    procurement_method,
                    procurement_category,
                    published_at,
                    close_at,
                    addendum_added

                FROM tender_sightings

                WHERE source_id = ?
                  AND source_row = ?
                """,
                (
                    source_id,
                    source_row,
                ),
            ).fetchone()

            if existing_sighting is None:

                # Save the new tender appearance.
                cursor = connection.execute(
                    """
                    INSERT INTO tender_sightings (
                        source_id,
                        source_row,
                        tender_ref,
                        title,
                        procuring_entity,
                        procurement_method,
                        procurement_category,
                        published_at,
                        close_at,
                        addendum_added
                    )

                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_id,
                        source_row,
                        *sighting_values,
                    ),
                )

                # Remember the newly created sighting ID.
                sighting_id = cursor.lastrowid

                sightings_inserted += 1

            else:

                # Reuse the existing sighting ID.
                sighting_id = existing_sighting[0]

                # Retrieve all previously stored values.
                saved_values = tuple(existing_sighting[1:])

                # Compare the complete observation.
                if saved_values != sighting_values:
                    raise ValueError(
                        "Conflicting sighting data: "
                        f"source row {source_row}"
                    )

                # An identical observation is a duplicate.
                sightings_skipped += 1

            # -------------------------------------------------
            # STEP 4: LINK THE ACQUISITION TO THE SIGHTING
            # -------------------------------------------------

            existing_link = connection.execute(
                """
                SELECT 1

                FROM acquisition_sightings

                WHERE acquisition_id = ?
                  AND sighting_id = ?
                """,
                (
                    acquisition_id,
                    sighting_id,
                ),
            ).fetchone()

            if existing_link is None:

                # Record which acquisition produced this sighting.
                connection.execute(
                    """
                    INSERT INTO acquisition_sightings (
                        acquisition_id,
                        sighting_id
                    )

                    VALUES (?, ?)
                    """,
                    (
                        acquisition_id,
                        sighting_id,
                    ),
                )

                links_inserted += 1

        # -------------------------------------------------
        # STEP 5: COMMIT THE COMPLETE IMPORT
        # -------------------------------------------------

        connection.commit()

    except Exception:

        # Undo all changes from this import.
        # This includes source registration and new relationships.
        connection.rollback()

        # Return the original error to the caller.
        raise

    finally:

        # Always close the database connection.
        connection.close()

    # Return the five import statistics.
    return (
        sources_inserted,
        acquisitions_inserted,
        sightings_inserted,
        links_inserted,
        sightings_skipped,
    )
