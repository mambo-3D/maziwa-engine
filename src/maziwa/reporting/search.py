"""
Maziwa Intelligence Engine
Read-only Tender Search

Searches immutable V3 tender sightings without changing source evidence.
By default, it presents the latest observation for each tender reference
and procuring entity while retaining access to the full observation history.
All user-supplied values are bound as SQL parameters.
"""
from datetime import date
from pathlib import Path
import sqlite3


def search_tenders(
    database_path: Path,
    *,
    query: str | None = None,
    procuring_entity: str | None = None,
    procurement_category: str | None = None,
    close_before: str | None = None,
    include_history: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    """
    Search V3 tender observations and return evidence provenance.

    The default result contains only the latest observation for each
    (tender reference, procuring entity) pair. Older observations remain
    immutable and can be requested with include_history=True.

    A deadline change is reported by comparing the latest observation's
    closing date with the immediately preceding observation. This is a
    detection signal for human review, not proof that an official addendum
    was issued.

    close_before is an ISO calendar date (YYYY-MM-DD). Records with a
    date-time value on that calendar date are included regardless of time.
    """
    database_path = Path(database_path)

    if not database_path.is_file():
        raise FileNotFoundError(database_path)
    if not isinstance(include_history, bool):
        raise ValueError("include_history must be a boolean")
    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or not 1 <= limit <= 500
    ):
        raise ValueError("limit must be an integer between 1 and 500")
    if (
        not isinstance(offset, int)
        or isinstance(offset, bool)
        or offset < 0
    ):
        raise ValueError("offset must be a non-negative integer")

    clauses = []
    parameters = []

    if query and query.strip():
        pattern = f"%{query.strip()}%"
        clauses.append(
            "(s.tender_ref LIKE ? COLLATE NOCASE "
            "OR s.title LIKE ? COLLATE NOCASE "
            "OR s.procuring_entity LIKE ? COLLATE NOCASE)"
        )
        parameters.extend((pattern, pattern, pattern))

    if procuring_entity and procuring_entity.strip():
        clauses.append("s.procuring_entity LIKE ? COLLATE NOCASE")
        parameters.append(f"%{procuring_entity.strip()}%")

    if procurement_category and procurement_category.strip():
        clauses.append("s.procurement_category = ? COLLATE NOCASE")
        parameters.append(procurement_category.strip())

    if close_before and close_before.strip():
        cutoff_date = close_before.strip()
        try:
            parsed_cutoff = date.fromisoformat(cutoff_date)
        except ValueError as error:
            raise ValueError(
                "close_before must be an ISO date in YYYY-MM-DD format"
            ) from error

        if parsed_cutoff.isoformat() != cutoff_date:
            raise ValueError(
                "close_before must be an ISO date in YYYY-MM-DD format"
            )

        # Compare the stored calendar-date prefix, not the full timestamp.
        # This includes Excel values such as "2027-01-15 16:00:00".
        clauses.append(
            "s.close_at IS NOT NULL AND substr(s.close_at, 1, 10) <= ?"
        )
        parameters.append(cutoff_date)

    if not include_history:
        clauses.append("s.latest_rank = 1")

    where_sql = " WHERE " + " AND ".join(clauses) if clauses else ""

    # Read-only mode prevents this reporting layer from mutating the DB.
    uri = f"{database_path.resolve().as_uri()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=10)
    connection.row_factory = sqlite3.Row

    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != 3:
            raise RuntimeError(
                f"Tender search requires V3 storage; found version {version}"
            )

        rows = connection.execute(
            f"""
            WITH sighting_provenance AS (
                SELECT
                    s.sighting_id,
                    s.tender_ref,
                    s.title,
                    s.procuring_entity,
                    s.procurement_method,
                    s.procurement_category,
                    s.published_at,
                    s.close_at,
                    s.addendum_added,
                    s.source_row,
                    f.source_sha256,
                    f.source_size_bytes,
                    COUNT(DISTINCT a.acquisition_id) AS acquisition_count,
                    MIN(a.ingested_at_utc) AS first_ingested_at_utc,
                    MAX(a.ingested_at_utc) AS last_ingested_at_utc,
                    strftime(
                        '%Y-%m-%dT%H:%M:%fZ',
                        MAX(
                            julianday(
                                COALESCE(
                                    a.source_retrieved_at_utc,
                                    a.ingested_at_utc
                                )
                            )
                        )
                    ) AS last_observed_at_utc,
                    MAX(
                        julianday(
                            COALESCE(
                                a.source_retrieved_at_utc,
                                a.ingested_at_utc
                            )
                        )
                    ) AS last_observed_order
                FROM tender_sightings AS s
                JOIN source_files AS f
                    ON f.source_id = s.source_id
                LEFT JOIN acquisition_sightings AS link
                    ON link.sighting_id = s.sighting_id
                LEFT JOIN source_acquisitions AS a
                    ON a.acquisition_id = link.acquisition_id
                GROUP BY s.sighting_id
            ),
            ranked_sightings AS (
                SELECT
                    *,
                    LAG(sighting_id) OVER tender_history
                        AS previous_sighting_id,
                    LAG(close_at) OVER tender_history
                        AS previous_close_at,
                    ROW_NUMBER() OVER tender_latest
                        AS latest_rank
                FROM sighting_provenance
                WINDOW
                    tender_history AS (
                        PARTITION BY
                            lower(trim(tender_ref)),
                            lower(trim(COALESCE(procuring_entity, '')))
                        ORDER BY
                            last_observed_order ASC,
                            sighting_id ASC
                    ),
                    tender_latest AS (
                        PARTITION BY
                            lower(trim(tender_ref)),
                            lower(trim(COALESCE(procuring_entity, '')))
                        ORDER BY
                            last_observed_order DESC,
                            sighting_id DESC
                    )
            )
            SELECT
                s.*,
                CASE WHEN s.latest_rank = 1 THEN 1 ELSE 0 END
                    AS is_latest,
                CASE
                    WHEN s.previous_sighting_id IS NOT NULL
                     AND s.previous_close_at IS NOT s.close_at
                    THEN 1
                    ELSE 0
                END AS deadline_changed
            FROM ranked_sightings AS s
            {where_sql}
            ORDER BY
                CASE WHEN s.latest_rank = 1 THEN 0 ELSE 1 END,
                CASE WHEN s.close_at IS NULL THEN 1 ELSE 0 END,
                s.close_at ASC,
                s.last_observed_order DESC,
                s.sighting_id DESC
            LIMIT ? OFFSET ?
            """,
            (*parameters, limit, offset),
        ).fetchall()

        return [dict(row) for row in rows]
    finally:
        connection.close()
