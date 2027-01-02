"""
Maziwa Intelligence Engine
Read-only Tender Search

Searches immutable V3 tender sightings without changing source evidence.
All user-supplied values are bound as SQL parameters.
"""
from pathlib import Path
import sqlite3


def search_tenders(
    database_path: Path,
    *,
    query: str | None = None,
    procuring_entity: str | None = None,
    procurement_category: str | None = None,
    close_before: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    """
    Search V3 tender sightings and return provenance-aware results.

    Dates are compared as stored ISO-8601 text. Callers should supply
    YYYY-MM-DD or the same sortable ISO format used during ingestion.
    """
    database_path = Path(database_path)

    if not database_path.is_file():
        raise FileNotFoundError(database_path)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
        raise ValueError("limit must be an integer between 1 and 500")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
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
        clauses.append("s.close_at IS NOT NULL AND s.close_at <= ?")
        parameters.append(close_before.strip())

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
                MAX(a.ingested_at_utc) AS last_ingested_at_utc
            FROM tender_sightings AS s
            JOIN source_files AS f ON f.source_id = s.source_id
            LEFT JOIN acquisition_sightings AS link
                ON link.sighting_id = s.sighting_id
            LEFT JOIN source_acquisitions AS a
                ON a.acquisition_id = link.acquisition_id
            {where_sql}
            GROUP BY s.sighting_id
            ORDER BY
                CASE WHEN s.close_at IS NULL THEN 1 ELSE 0 END,
                s.close_at ASC,
                s.sighting_id ASC
            LIMIT ? OFFSET ?
            """,
            (*parameters, limit, offset),
        ).fetchall()

        return [dict(row) for row in rows]
    finally:
        connection.close()
