"""
Maziwa Intelligence Engine
V5 Tender Import Command

Import an already-authorized local Excel workbook through the V5 pipeline.
This command does not download source files.
"""

import argparse
from pathlib import Path

from maziwa.pipeline import ingest_excel_workbook


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line interface."""

    parser = argparse.ArgumentParser(
        description="Preserve and import an authorized tender workbook into V5."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("apiactive-tenders.xlsx"),
        help="Local Excel workbook to import.",
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=Path("data/maziwa-v5.db"),
        help="V5 SQLite database path.",
    )
    parser.add_argument(
        "--evidence-root",
        type=Path,
        default=Path("evidence"),
        help="Content-addressed evidence directory.",
    )
    parser.add_argument(
        "--acquisition-key",
        required=True,
        help="Unique key for this acquisition event; reuse only for a retry.",
    )
    parser.add_argument(
        "--source-url",
        help="Original authorized source URL, if known.",
    )
    parser.add_argument(
        "--retrieved-at",
        help="ISO-8601 retrieval timestamp with timezone, if known.",
    )
    parser.add_argument(
        "--source-published-at",
        help="ISO-8601 publication/effective timestamp of this source artifact, with timezone.",
    )
    parser.add_argument(
        "--terms-url",
        help="URL describing the source's access or reuse terms, if known.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="Optional positive candidate limit. Default: scan the full sheet.",
    )
    return parser


def main() -> int:
    """Run one V5 import and print its summary."""

    args = build_parser().parse_args()

    result = ingest_excel_workbook(
        args.source,
        evidence_root=args.evidence_root,
        database_path=args.database,
        acquisition_key=args.acquisition_key,
        source_url=args.source_url,
        source_retrieved_at_utc=args.retrieved_at,
        source_published_at_utc=args.source_published_at,
        source_terms_url=args.terms_url,
        limit=args.limit,
    )

    print("\n=== MAZIWA V5 IMPORT REPORT ===")
    print(f"Evidence SHA-256: {result.evidence.sha256}")
    print(f"Evidence path: {result.evidence.storage_path}")
    print(f"Evidence already existed: {result.evidence.duplicate}")
    print(f"Candidates found: {result.candidates_found}")
    print(f"New sources: {result.sources_inserted}")
    print(f"New acquisitions: {result.acquisitions_inserted}")
    print(f"New sightings: {result.sightings_inserted}")
    print(f"New acquisition links: {result.links_inserted}")
    print(f"Existing sightings skipped: {result.sightings_skipped}")
    print(f"V5 database: {args.database}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
