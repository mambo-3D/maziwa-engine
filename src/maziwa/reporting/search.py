"""
Maziwa Intelligence Engine
Read-only Tender Search

Searches immutable V6 tender sightings. Version ordering uses source
publication time when known, then source retrieval time, then the tender's
published date. Database insertion time is never used as publication
chronology. Ties and missing timestamps are surfaced as uncertain.
"""
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from maziwa.geography.kura_region import resolve_kura_region
from maziwa.ingestion.opportunity_type import classify_opportunity_type
from maziwa.ingestion.road_classifier import classify_road_work
from maziwa.preservation.verification import verify_evidence_object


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


def _deadline_event_key(row: dict) -> str | None:
    """Create a stable identifier for one evidenced deadline transition."""
    current_id = row.get("alert_sighting_id")
    previous_id = row.get("alert_previous_sighting_id")

    if current_id is None or previous_id is None:
        return None

    identity = {
        "tender_ref": str(row.get("tender_ref") or "").strip().casefold(),
        "procuring_entity": str(
            row.get("procuring_entity") or ""
        ).strip().casefold(),
        "previous_sighting_id": int(previous_id),
        "current_sighting_id": int(current_id),
        "previous_close_at": row.get("alert_previous_close_at"),
        "current_close_at": row.get("alert_current_close_at"),
    }

    canonical = json.dumps(
        identity,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")

    return sha256(canonical).hexdigest()


def _search(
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
    evidence_root: Path | None = None,
) -> list[dict]:
    """Shared read-only query implementation for general and open reports."""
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

    uncertain_chronology = (
        "s.chronology_status IN ('AMBIGUOUS', 'MIXED_BASIS', 'UNVERIFIED')"
    )

    if open_as_of is not None:
        # Keep every competing row when an unresolved tender has an
        # OPEN or UNKNOWN candidate. An EXPIRED sibling is still useful
        # evidence of the deadline conflict and is labelled as such.
        clauses.append(
            "("
            "(s.latest_rank = 1 AND "
            "s.tender_status IN ('OPEN', 'UNKNOWN')) "
            "OR ("
            + uncertain_chronology
            + " AND EXISTS ("
            "SELECT 1 FROM classified_rows AS candidate "
            "WHERE lower(trim(candidate.tender_ref)) = "
            "lower(trim(s.tender_ref)) "
            "AND lower(trim(COALESCE(candidate.procuring_entity, ''))) = "
            "lower(trim(COALESCE(s.procuring_entity, ''))) "
            "AND candidate.tender_status IN ('OPEN', 'UNKNOWN')"
            "))"
            ")"
        )
    elif not include_history:
        # A deterministic ID tie-break is useful for SQL ordering only.
        # It must never hide competing rows or claim one is authoritative.
        clauses.append(
            "(s.latest_rank = 1 OR " + uncertain_chronology + ")"
        )

    where_sql = " WHERE " + " AND ".join(clauses) if clauses else ""

    if open_as_of is not None:
        classification_cte = """
            ,
            classified_rows AS (
                SELECT
                    o.*,
                    CASE
                        WHEN o.close_at IS NULL OR trim(o.close_at) = ''
                            THEN 'UNKNOWN'
                        WHEN substr(o.close_at, 1, 10) GLOB
                             '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
                         AND date(substr(o.close_at, 1, 10)) =
                             substr(o.close_at, 1, 10)
                            THEN CASE
                                WHEN date(substr(o.close_at, 1, 10)) >= date(?)
                                    THEN 'OPEN'
                                ELSE 'EXPIRED'
                            END
                        ELSE 'UNKNOWN'
                    END AS tender_status
                FROM output_rows AS o
            )
        """
        source_cte = "classified_rows"
        order_sql = """
            ORDER BY
                CASE WHEN s.tender_status = 'OPEN' THEN 0 ELSE 1 END,
                CASE WHEN s.tender_status = 'OPEN'
                    THEN date(substr(s.close_at, 1, 10))
                END ASC,
                CASE WHEN s.tender_status = 'UNKNOWN'
                    THEN s.tender_ref
                END ASC,
                s.chronology_order DESC,
                s.sighting_id DESC
        """
        query_parameters = (open_as_of, *parameters, limit, offset)
    else:
        classification_cte = ""
        source_cte = "output_rows"
        order_sql = """
            ORDER BY
                CASE WHEN s.latest_rank = 1 THEN 0 ELSE 1 END,
                CASE WHEN s.close_at IS NULL THEN 1 ELSE 0 END,
                s.close_at ASC,
                s.chronology_order DESC,
                s.sighting_id DESC
        """
        query_parameters = (*parameters, limit, offset)

    uri = f"{database_path.resolve().as_uri()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=10)
    connection.row_factory = sqlite3.Row

    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != 6:
            raise RuntimeError(
                f"Tender search requires V6 storage; found version {version}"
            )

        # Keep integrity verification and report queries on one SQLite snapshot.
        connection.execute("BEGIN")

        from maziwa.preservation.record_integrity import verify_record_integrity
        integrity_state = verify_record_integrity(connection)
        if not integrity_state["ok"]:
            raise RuntimeError(
                "Tender search refused because historical record integrity "
                f"verification failed: {integrity_state}"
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
                    a.source_published_at_utc,
                    ROW_NUMBER() OVER (
                        PARTITION BY link.sighting_id
                        ORDER BY
                            COALESCE(
                                julianday(a.source_published_at_utc),
                                julianday(a.source_retrieved_at_utc)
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
                    latest.source_published_at_utc,
                    COUNT(DISTINCT a.acquisition_id) AS acquisition_count,
                    MIN(a.ingested_at_utc) AS first_ingested_at_utc,
                    MAX(a.ingested_at_utc) AS last_ingested_at_utc,
                    MAX(julianday(a.source_published_at_utc))
                        AS source_published_order,
                    MAX(julianday(a.source_retrieved_at_utc))
                        AS source_retrieved_order,
                    julianday(s.published_at) AS tender_published_order,
                    COALESCE(
                        MAX(julianday(a.source_published_at_utc)),
                        MAX(julianday(a.source_retrieved_at_utc)),
                        julianday(s.published_at)
                    ) AS chronology_order,
                    CASE
                        WHEN MAX(julianday(a.source_published_at_utc)) IS NOT NULL
                            THEN 'SOURCE_PUBLICATION'
                        WHEN MAX(julianday(a.source_retrieved_at_utc)) IS NOT NULL
                            THEN 'SOURCE_RETRIEVAL'
                        WHEN julianday(s.published_at) IS NOT NULL
                            THEN 'TENDER_PUBLICATION'
                        ELSE 'UNKNOWN'
                    END AS chronology_basis,
                    strftime(
                        '%Y-%m-%dT%H:%M:%fZ',
                        MAX(julianday(a.source_retrieved_at_utc))
                    ) AS last_observed_at_utc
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
                    p.*,
                    LAG(sighting_id) OVER tender_history
                        AS previous_sighting_id,
                    LAG(close_at) OVER tender_history
                        AS previous_close_at,
                    LAG(chronology_order) OVER tender_history
                        AS previous_chronology_order,
                    ROW_NUMBER() OVER tender_latest
                        AS latest_rank
                FROM sighting_provenance AS p
                WINDOW
                    tender_history AS (
                        PARTITION BY
                            lower(trim(tender_ref)),
                            lower(trim(COALESCE(procuring_entity, '')))
                        ORDER BY chronology_order ASC, sighting_id ASC
                    ),
                    tender_latest AS (
                        PARTITION BY
                            lower(trim(tender_ref)),
                            lower(trim(COALESCE(procuring_entity, '')))
                        ORDER BY chronology_order DESC, sighting_id DESC
                    )
            ),
            tender_metrics AS (
                SELECT
                    lower(trim(tender_ref)) AS tender_ref_key,
                    lower(trim(COALESCE(procuring_entity, ''))) AS entity_key,
                    COUNT(*) AS observation_count,
                    COUNT(DISTINCT NULLIF(trim(close_at), ''))
                        AS distinct_deadline_count,
                    MAX(chronology_order) AS max_chronology_order,
                    COUNT(DISTINCT chronology_basis) AS chronology_basis_count
                FROM ranked_sightings
                GROUP BY
                    lower(trim(tender_ref)),
                    lower(trim(COALESCE(procuring_entity, '')))
            ),
            chronology_ties AS (
                SELECT
                    lower(trim(tender_ref)) AS tender_ref_key,
                    lower(trim(COALESCE(procuring_entity, ''))) AS entity_key,
                    chronology_order,
                    COUNT(*) AS tie_count
                FROM ranked_sightings
                GROUP BY
                    lower(trim(tender_ref)),
                    lower(trim(COALESCE(procuring_entity, ''))),
                    chronology_order
            ),
            tie_metrics AS (
                SELECT
                    tender_ref_key,
                    entity_key,
                    MAX(tie_count) AS largest_tie_count
                FROM chronology_ties
                WHERE chronology_order IS NOT NULL
                GROUP BY tender_ref_key, entity_key
            ),
            metrics_with_ties AS (
                SELECT
                    m.*,
                    COALESCE(t.largest_tie_count, 0) AS largest_tie_count
                FROM tender_metrics AS m
                LEFT JOIN tie_metrics AS t
                  ON t.tender_ref_key = m.tender_ref_key
                 AND t.entity_key = m.entity_key
            ),
            chronology_assessed AS (
                SELECT
                    r.*,
                    m.observation_count,
                    m.max_chronology_order,
                    CASE
                        WHEN m.observation_count = 1
                            THEN 'SINGLE_OBSERVATION'
                        WHEN m.max_chronology_order IS NULL
                            THEN 'UNVERIFIED'
                        WHEN m.chronology_basis_count > 1
                            THEN 'MIXED_BASIS'
                        WHEN m.largest_tie_count > 1
                            THEN 'AMBIGUOUS'
                        ELSE 'ORDERED'
                    END AS chronology_status,
                    CASE
                        WHEN m.observation_count > 1
                         AND (
                            m.max_chronology_order IS NULL
                            OR m.chronology_basis_count > 1
                            OR m.largest_tie_count > 1
                         )
                         AND m.distinct_deadline_count > 1
                            THEN 1
                        ELSE 0
                    END AS unresolved_deadline_conflict
                FROM ranked_sightings AS r
                JOIN metrics_with_ties AS m
                  ON m.tender_ref_key = lower(trim(r.tender_ref))
                 AND m.entity_key =
                     lower(trim(COALESCE(r.procuring_entity, '')))
            ),
            deadline_event_candidates AS (
                SELECT
                    c.*,
                    ROW_NUMBER() OVER (
                        PARTITION BY
                            lower(trim(c.tender_ref)),
                            lower(trim(COALESCE(c.procuring_entity, '')))
                        ORDER BY c.chronology_order DESC, c.sighting_id DESC
                    ) AS event_rank
                FROM chronology_assessed AS c
                WHERE c.chronology_status = 'ORDERED'
                  AND c.previous_sighting_id IS NOT NULL
                  AND c.previous_chronology_order IS NOT NULL
                  AND c.chronology_order > c.previous_chronology_order
                  AND c.previous_close_at IS NOT c.close_at
            ),
            latest_deadline_events AS (
                SELECT
                    lower(trim(tender_ref)) AS tender_ref_key,
                    lower(trim(COALESCE(procuring_entity, ''))) AS entity_key,
                    previous_sighting_id AS alert_previous_sighting_id,
                    sighting_id AS alert_sighting_id,
                    previous_close_at AS alert_previous_close_at,
                    close_at AS alert_current_close_at,
                    chronology_basis AS alert_chronology_basis
                FROM deadline_event_candidates
                WHERE event_rank = 1
            ),
            output_rows AS (
                SELECT
                    c.*,
                    CASE
                        WHEN c.chronology_status IN (
                            'AMBIGUOUS', 'MIXED_BASIS', 'UNVERIFIED'
                        )
                            THEN NULL
                        WHEN c.latest_rank = 1 THEN 1
                        ELSE 0
                    END AS is_latest,
                    CASE
                        WHEN c.chronology_status IN (
                            'AMBIGUOUS', 'MIXED_BASIS', 'UNVERIFIED'
                        )
                            THEN 'UNRESOLVED'
                        WHEN c.latest_rank = 1 THEN 'LATEST'
                        ELSE 'HISTORICAL'
                    END AS latest_status,
                    CASE
                        WHEN c.chronology_status = 'ORDERED'
                         AND c.previous_sighting_id IS NOT NULL
                         AND c.previous_chronology_order IS NOT NULL
                         AND c.chronology_order > c.previous_chronology_order
                         AND c.previous_close_at IS NOT c.close_at
                        THEN 1
                        ELSE 0
                    END AS deadline_changed,
                    e.alert_previous_sighting_id,
                    e.alert_sighting_id,
                    e.alert_previous_close_at,
                    e.alert_current_close_at,
                    e.alert_chronology_basis
                FROM chronology_assessed AS c
                LEFT JOIN latest_deadline_events AS e
                  ON e.tender_ref_key = lower(trim(c.tender_ref))
                 AND e.entity_key =
                     lower(trim(COALESCE(c.procuring_entity, '')))
            )
            {classification_cte}
            SELECT *
            FROM {source_cte} AS s
            {where_sql}
            {order_sql}
            LIMIT ? OFFSET ?
            """,
            query_parameters,
        ).fetchall()

        # Load cross-source supporting documents for the selected tender rows.
        # These records are distinct from acquisition_sightings: their source
        # document may differ from the workbook that produced the tender row.
        supporting_evidence_by_sighting = {}
        if rows:
            selected_sighting_ids = [int(row["sighting_id"]) for row in rows]
            placeholders = ",".join("?" for _ in selected_sighting_ids)
            supporting_rows = connection.execute(
                f"""
                SELECT
                    link.sighting_id,
                    link.evidence_link_id,
                    link.evidence_role,
                    link.link_basis,
                    link.link_note,
                    link.linked_at_utc,
                    acquisition.acquisition_key,
                    acquisition.source_file,
                    acquisition.source_url,
                    acquisition.source_terms_url,
                    acquisition.source_retrieved_at_utc,
                    acquisition.source_published_at_utc,
                    source.source_sha256,
                    source.source_size_bytes
                FROM sighting_evidence_links AS link
                JOIN source_acquisitions AS acquisition
                    ON acquisition.acquisition_id = link.acquisition_id
                JOIN source_files AS source
                    ON source.source_id = acquisition.source_id
                WHERE link.sighting_id IN ({placeholders})
                ORDER BY link.sighting_id, link.evidence_link_id
                """,
                selected_sighting_ids,
            ).fetchall()

            for supporting_row in supporting_rows:
                supporting_evidence_by_sighting.setdefault(
                    int(supporting_row["sighting_id"]), []
                ).append(dict(supporting_row))

        latest_reviews = {}
        for review in connection.execute(
            """
            SELECT event_key, review_status, reviewer, review_note, reviewed_at_utc
            FROM deadline_alert_reviews
            ORDER BY review_id ASC
            """
        ):
            latest_reviews[review["event_key"]] = dict(review)

        results = []
        evidence_status_cache = {}
        for sqlite_row in rows:
            result = dict(sqlite_row)

            # Classification is derived from the preserved title, not stored
            # as a verified fact in the immutable observation.
            road_assessment = classify_road_work(result.get("title"))
            result["road_work_classification"] = road_assessment.category.value
            result["road_work_reason"] = road_assessment.reason
            result["road_work_classification_basis"] = "TITLE_ONLY"
            result["road_work_review_required"] = road_assessment.is_candidate

            opportunity = classify_opportunity_type(
                result.get("title"),
                road_assessment=road_assessment,
            )
            result["opportunity_type"] = opportunity.category.value
            result["opportunity_type_reason"] = opportunity.reason
            result["opportunity_type_basis"] = "TITLE_RULES"
            result["opportunity_type_review_required"] = opportunity.review_required

            region = resolve_kura_region(result.get("tender_ref"))
            result["geographic_region"] = (
                region.region.value if region.region is not None else None
            )
            result["geographic_region_status"] = region.status
            result["geographic_region_basis"] = region.basis
            result["geographic_region_reference_code"] = region.reference_code
            result["geographic_region_review_required"] = region.review_required

            event_key = _deadline_event_key(result)
            review = latest_reviews.get(event_key) if event_key else None

            result["deadline_alert_event_key"] = event_key
            result["deadline_alert_pending"] = bool(
                event_key is not None
                and (
                    review is None
                    or review["review_status"] == "reopened"
                )
            )
            result["deadline_alert_review_status"] = (
                review["review_status"] if review else None
            )
            result["deadline_alert_reviewer"] = (
                review["reviewer"] if review else None
            )
            result["deadline_alert_reviewed_at_utc"] = (
                review["reviewed_at_utc"] if review else None
            )
            result["deadline_alert_review_note"] = (
                review["review_note"] if review else None
            )
            result["unresolved_deadline_conflict"] = bool(
                result.get("unresolved_deadline_conflict")
            )
            result["human_review_required"] = bool(
                result["deadline_alert_pending"]
                or result.get("deadline_changed")
                or result["unresolved_deadline_conflict"]
                or result["road_work_review_required"]
                or result["opportunity_type_review_required"]
                or result["geographic_region_review_required"]
            )

            # Verify the original observation source.
            if evidence_root is None:
                integrity_status = "NOT_CHECKED"
            else:
                cache_key = (
                    result.get("source_sha256"),
                    result.get("source_size_bytes"),
                )
                if cache_key not in evidence_status_cache:
                    evidence_status_cache[cache_key] = verify_evidence_object(
                        evidence_root,
                        cache_key[0],
                        cache_key[1],
                    )
                integrity_status = evidence_status_cache[cache_key]

            result["evidence_integrity_status"] = integrity_status

            # Verify every independently acquired supporting document.
            linked_evidence = supporting_evidence_by_sighting.get(
                int(result["sighting_id"]), []
            )
            for supporting_item in linked_evidence:
                support_cache_key = (
                    supporting_item["source_sha256"],
                    supporting_item["source_size_bytes"],
                )
                if evidence_root is None:
                    support_status = "NOT_CHECKED"
                else:
                    if support_cache_key not in evidence_status_cache:
                        evidence_status_cache[support_cache_key] = verify_evidence_object(
                            evidence_root,
                            support_cache_key[0],
                            support_cache_key[1],
                        )
                    support_status = evidence_status_cache[support_cache_key]
                supporting_item["evidence_integrity_status"] = support_status

            if not linked_evidence:
                supporting_integrity_status = "NONE"
            elif evidence_root is None:
                supporting_integrity_status = "NOT_CHECKED"
            elif all(
                item["evidence_integrity_status"] == "VERIFIED"
                for item in linked_evidence
            ):
                supporting_integrity_status = "VERIFIED"
            else:
                supporting_integrity_status = "ISSUES"

            result["supporting_evidence"] = linked_evidence
            result["supporting_evidence_count"] = len(linked_evidence)
            result["supporting_evidence_integrity_status"] = supporting_integrity_status
            result["supporting_evidence_json"] = json.dumps(
                linked_evidence,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            result["human_review_required"] = bool(
                result["human_review_required"]
                or integrity_status != "VERIFIED"
                or supporting_integrity_status not in {"NONE", "VERIFIED"}
            )

            basis = result.get("alert_chronology_basis")
            # This describes the timestamp basis used for chronology only.
            # It is not a score of source authenticity or evidence quality.
            result["chronology_basis_confidence"] = {
                "SOURCE_PUBLICATION": "HIGH",
                "SOURCE_RETRIEVAL": "MEDIUM",
                "TENDER_PUBLICATION": "LOW",
            }.get(basis) if event_key else None

            results.append(result)

        return results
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
    evidence_root: Path | None = None,
) -> list[dict]:
    """
    Search V6 tender observations and return evidence provenance.

    Database insertion time is not used to determine version chronology.
    When observations cannot be ordered reliably, chronology_status explains
    the uncertainty instead of presenting a false authoritative latest row.
    Deadline alerts remain pending until a review action is appended.
    """
    return _search(
        database_path,
        query=query,
        procuring_entity=procuring_entity,
        procurement_category=procurement_category,
        close_before=close_before,
        include_history=include_history,
        limit=limit,
        offset=offset,
        evidence_root=evidence_root,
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
    evidence_root: Path | None = None,
) -> list[dict]:
    """
    Return latest open opportunities plus separately labelled unknown dates.

    The explicit ISO calendar date is inclusive. Expired records are filtered
    before LIMIT/OFFSET. Missing and unrecognised closing dates are returned
    with tender_status='UNKNOWN', never 'OPEN'.
    """
    return _search(
        database_path,
        query=query,
        procuring_entity=procuring_entity,
        procurement_category=procurement_category,
        limit=limit,
        offset=offset,
        open_as_of=as_of,
        evidence_root=evidence_root,
    )
