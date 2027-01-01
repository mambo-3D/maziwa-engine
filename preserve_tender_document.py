"""Preserve a supporting document and link it to one tender observation."""

import argparse
from pathlib import Path

from maziwa.ingestion.sqlite_store import register_sighting_evidence
from maziwa.preservation.store import EvidenceStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Preserve a supporting source document and link it to one existing "
            "Maziwa tender sighting."
        )
    )
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, default=Path("data/evidence"))
    parser.add_argument("--tender-ref", required=True)
    parser.add_argument("--acquisition-key", required=True)
    parser.add_argument(
        "--evidence-role",
        required=True,
        choices=(
            "TENDER_NOTICE",
            "ADDENDUM",
            "BIDDING_DOCUMENT",
            "OCR_DERIVATIVE",
            "OTHER",
        ),
    )
    parser.add_argument("--link-basis", required=True)
    parser.add_argument("--link-note")
    parser.add_argument("--source-url")
    parser.add_argument("--retrieved-at", help="ISO-8601 timestamp including timezone.")
    parser.add_argument("--source-published-at", help="ISO-8601 timestamp including timezone.")
    parser.add_argument("--terms-url")
    return parser


def main() -> int:
    args = build_parser().parse_args()

    evidence = EvidenceStore(args.evidence_root).preserve(args.source)

    result = register_sighting_evidence(
        database_path=args.database,
        source_file=evidence.original_filename,
        source_sha256=evidence.sha256,
        source_size_bytes=evidence.size_bytes,
        acquisition_key=args.acquisition_key,
        tender_ref=args.tender_ref,
        evidence_role=args.evidence_role,
        link_basis=args.link_basis,
        link_note=args.link_note,
        source_url=args.source_url,
        source_retrieved_at_utc=args.retrieved_at,
        source_published_at_utc=args.source_published_at,
        source_terms_url=args.terms_url,
    )

    print("\n=== MAZIWA SUPPORTING EVIDENCE REGISTRATION ===")
    print(f"Evidence SHA-256: {evidence.sha256}")
    print(f"Evidence path: {evidence.storage_path}")
    print(f"Evidence already existed: {evidence.duplicate}")
    print(f"Tender reference: {result['tender_ref']}")
    print(f"Tender title: {result['sighting_title']}")
    print(f"Tender sighting ID: {result['sighting_id']}")
    print(f"Source inserted: {result['source_inserted']}")
    print(f"Acquisition inserted: {result['acquisition_inserted']}")
    print(f"Evidence link inserted: {result['evidence_link_inserted']}")
    print(f"Evidence link ID: {result['evidence_link_id']}")
    print(f"V6 database: {args.database}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
