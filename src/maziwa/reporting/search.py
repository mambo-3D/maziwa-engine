"""
Maziwa Intelligence Engine
Read-only Tender Search

The general search retains historical behaviour. A dedicated open-tender
search filters expired deadlines before pagination and reports undated or
unrecognised closing dates separately as UNKNOWN.
"""
from datetime import date
from pathlib import Path
import sqlite3


def _validate_iso_date(value: str, field_name: str) -> str:
    """Validate a date-only ISO value for reproducible reporting."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be an ISO date in YYYY-MM-DD format")
    candidate = value.strip()
    try:
        parsed = date.fromisoformat(candidate)
    except ValueError as error:
        raise ValueError(
            f"{field_name} must be an ISO date in YYYY-MM-DD format"
        ) from error
    if parsed.isoformat() != candidate:
        raise ValueError(
            f"{field_name} must be an ISO date in YYYY-MM-DD format"
        )
    return candidate


def _search_tenders(
    database_path: Path,
    *,
    query: str | None = None,
    procuring_entity: str | None = None,
    procurement_category: str | None = None,
    close_before: str | None = None,
    include_history: bool = False,
    limit: int = 50,
    offset: int = 0,
    open_as_of: str | None = None,
) -> list[dict]:
    """Shared read-only query implementation for tender reports."""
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
    if open_as_of is not None:
        open_as_of = _validate_iso_date(open_as_of, "as_of")
        if include_history:
            raise ValueError("Open-tender reports always use the latest observation")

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
        if open_as_of is not None:
            raise ValueError("close_before cannot be combined with an open-tender report")
        cutoff_date = _validate_iso_date(close_before, "close_before")
        clauses.append(
            "s.close_at IS NOT NULL AND substr(s.close_at, 1, 10) <= ?"
        )
        parameters.append(cutoff_date)

    if open_as_of is not None:
        clauses.extend((
            "s.latest_rank = 1",
            "s.tender_status IN ('OPEN', 'UNKNOWN')",
        ))
    elif not include_history:
        clauses.append("s.latest_rank = 1")

    where_sql = " WHERE " + " AND ".join(clauses) if clauses else ""

    if open_as_of is not None:
        classification_cte = """
            ,
            classified_sightings AS (
                SELECT
                    *,
                    CASE
                        WHEN close_at IS NULL OR trim(close_at) = ''
                            THEN 'UNKNOWN'
                        WHEN substr(close_at, 1, 10) GLOB
                             '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
                         AND date(substr(close_at, 1, 10)) =
                             substr(close_at, 1, 10)
                            THEN CASE
                                WHEN date(substr(close_at, 1, 10)) >= date(?)
                                    THEN 'OPEN'
                                ELSE 'EXPIRED'
                            END
                        ELSE 'UNKNOWN'
                    END AS tender_status
                FROM ranked_sightings
            )
        """
        source_cte = "classified_sightings"
        order_sql = """
            ORDER BY
                CASE WHEN s.tender_status = 'OPEN' THEN 0 ELSE 1 END,
                CASE WHEN s.tender_status = 'OPEN'
                    THEN date(substr(s.close_at, 1, 10))
                END ASC,
                CASE WHEN s.tender_status = 'UNKNOWN'
                    THEN s.tender_ref
                END ASC,
                s.last_observed_order DESC,
                s.sighting_id DESC
        """
        query_parameters = (open_as_of, *parameters, limit, offset)
    else:
        classification_cte = ""
        source_cte = "ranked_sightings"
        order_sql = """
            ORDER BY
                CASE WHEN s.latest_rank = 1 THEN 0 ELSE 1 END,
                CASE WHEN s.close_at IS NULL THEN 1 ELSE 0 END,
                s.close_at ASC,
                s.last_observed_order DESC,
                s.sighting_id DESC
        """
        query_parameters = (*parameters, limit, offset)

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
            WITH latest_acquisitions AS (
                SELECT
                    link.sighting_id,
                    a.source_file,
                    a.source_url,
                    a.source_terms_url,
                    a.source_retrieved_at_utc,
                    ROW_NUMBER() OVER (
                        PARTITION BY link.sighting_id
                        ORDER BY
                            julianday(
                                COALESCE(
                                    a.source_retrieved_at_utc,
                                    a.ingested_at_utc
                                )
                            ) DESC,
                            a.acquisition_id DESC
                    ) AS acquisition_rank
                FROM acquisition_sightings AS link
                JOIN source_acquisitions AS a
                    ON a.acquisition_id = link.acquisition_id
            ),
            sighting_provenance AS (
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
                    latest.source_file,
                    latest.source_url,
                    latest.source_terms_url,
                    latest.source_retrieved_at_utc,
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
                LEFT JOIN latest_acquisitions AS latest
                    ON latest.sighting_id = s.sighting_id
                   AND latest.acquisition_rank = 1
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
            {classification_cte}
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
            FROM {source_cte} AS s
            {where_sql}
            {order_sql}
            LIMIT ? OFFSET ?
            """,
            query_parameters,
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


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
    Search V3 observations, returning the latest version by default.

    Earlier observations remain available with include_history=True.
    Deadline changes are review signals, not proof of official addenda.
    """
    return _search_tenders(
        database_path,
        query=query,
        procuring_entity=procuring_entity,
        procurement_category=procurement_category,
        close_before=close_before,
        include_history=include_history,
        limit=limit,
        offset=offset,
    )


def search_open_tenders(
    database_path: Path,
    *,
    as_of: str,
    query: str | None = None,
    procuring_entity: str | None = None,
    procurement_category: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    """
    Return latest open opportunities plus separately labelled unknown dates.

    The explicit ISO calendar date is inclusive: a tender closing on that
    date remains open for the calendar day. Expired records are filtered
    before LIMIT/OFFSET. Missing and unrecognised deadlines are returned
    with tender_status='UNKNOWN', never 'OPEN'.
    """
    return _search_tenders(
        database_path,
        query=query,
        procuring_entity=procuring_entity,
        procurement_category=procurement_category,
        limit=limit,
        offset=offset,
        open_as_of=as_of,
    )
