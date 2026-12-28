"""
Maziwa Intelligence Engine
Local Excel Ingestion Pipeline

Purpose:
    Connect evidence preservation, extraction, and V4 storage
    into one repeatable operation for an already-authorized local file.

This module does not download sources or bypass access controls.
The caller is responsible for obtaining the source lawfully and
providing an acquisition key that identifies this acquisition event.
"""

from dataclasses import dataclass
from pathlib import Path

from maziwa.ingestion.excel_reader import read_road_tender_candidates
from maziwa.ingestion.sqlite_store import save_sightings
from maziwa.preservation.store import EvidenceStore, StoredEvidence


@dataclass(frozen=True)
class IngestionResult:
    """Immutable summary of one completed local ingestion."""

    evidence: StoredEvidence
    candidates_found: int
    sources_inserted: int
    acquisitions_inserted: int
    sightings_inserted: int
    links_inserted: int
    sightings_skipped: int


def ingest_excel_workbook(
    source_path: Path,
    *,
    evidence_root: Path,
    database_path: Path,
    acquisition_key: str,
    source_url: str | None = None,
    source_retrieved_at_utc: str | None = None,
    source_terms_url: str | None = None,
    source_published_at_utc: str | None = None,
    limit: int | None = None,
) -> IngestionResult:
    """
    Preserve, extract, and store an authorized local Excel workbook.

    Processing order:
        1. Preserve and verify the original bytes.
        2. Extract candidates from the preserved copy, never the original.
        3. Store source, acquisition, sightings, and provenance in V4.

    By default, the complete worksheet is scanned. A positive limit can
    be supplied when a caller deliberately wants to cap extraction.

    Evidence preservation intentionally happens before database writes.
    If extraction or storage fails, the preserved evidence remains available
    for investigation and a safe retry; it is never silently discarded.

    Repeating the same acquisition_key is treated by the storage layer as
    a retry. A genuinely new acquisition must use a new acquisition_key.
    """

    source_path = Path(source_path)
    database_path = Path(database_path)

    if not source_path.is_file():
        raise FileNotFoundError(source_path)

    if not isinstance(acquisition_key, str) or not acquisition_key.strip():
        raise ValueError("acquisition_key must be non-empty text.")

    if limit is not None and (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit < 1
    ):
        raise ValueError("limit must be a positive integer or None.")

    evidence = EvidenceStore(Path(evidence_root)).preserve(source_path)

    records = read_road_tender_candidates(
        evidence.storage_path,
        limit=limit,
    )

    (
        sources_inserted,
        acquisitions_inserted,
        sightings_inserted,
        links_inserted,
        sightings_skipped,
    ) = save_sightings(
        records=records,
        database_path=database_path,
        source_file=evidence.original_filename,
        source_sha256=evidence.sha256,
        source_size_bytes=evidence.size_bytes,
        acquisition_key=acquisition_key.strip(),
        source_url=source_url,
        source_retrieved_at_utc=source_retrieved_at_utc,
        source_terms_url=source_terms_url,
        source_published_at_utc=source_published_at_utc,
    )

    return IngestionResult(
        evidence=evidence,
        candidates_found=len(records),
        sources_inserted=sources_inserted,
        acquisitions_inserted=acquisitions_inserted,
        sightings_inserted=sightings_inserted,
        links_inserted=links_inserted,
        sightings_skipped=sightings_skipped,
    )
