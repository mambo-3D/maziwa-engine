"""
Maziwa Intelligence Engine
Procurement Report Command

Search the V3 evidence database and export a provenance-aware CSV report.
The command is read-only with respect to the database.
"""

import argparse
from pathlib import Path
import sys

from maziwa.reporting.csv_export import write_tender_report
from maziwa.reporting.search import search_open_tenders, search_tenders


def build_parser() -> argparse.ArgumentParser:
    """Build the procurement report command-line interface."""
    parser = argparse.ArgumentParser(
        description="Search Maziwa V3 and export a procurement CSV report."
    )
    parser.add_argument(
        "--database",
        type=Path,
        required=True,
        help="Path to an existing V3 SQLite database.",
    )
    parser.add_argument(
        "--evidence-root",
        type=Path,
        default=Path("evidence"),
        help="Content-addressed evidence root used to verify report sources.",
    )
    parser.add_argument("--query", help="Search tender reference, title or entity.")
    parser.add_argument("--procuring-entity", help="Filter by procuring entity.")
    parser.add_argument("--category", help="Exact procurement category filter.")
    parser.add_argument(
        "--close-before",
        help="Include latest tenders closing on or before this ISO date.",
    )
    parser.add_argument(
        "--open-tenders",
        action="store_true",
        help="Report open opportunities and separately labelled unknown deadlines.",
    )
    parser.add_argument(
        "--as-of",
        help="Required ISO calendar date for --open-tenders; inclusive of that day.",
    )
    parser.add_argument(
        "--include-history",
        action="store_true",
        help="Include earlier immutable observations as well as latest versions.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum results (1-500; default: 50).",
    )
    parser.add_argument(
        "--offset",
        type=int,
        default=0,
        help="Number of results to skip (default: 0).",
    )
    parser.add_argument(
        "--output",
        default="-",
        help="CSV destination. Use '-' for stdout. Existing files are never overwritten.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run one read-only procurement search and export its results."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.open_tenders:
        if not args.as_of:
            parser.error("--as-of is required when --open-tenders is used")
        if args.close_before:
            parser.error("--close-before cannot be combined with --open-tenders")
        if args.include_history:
            parser.error("--include-history cannot be combined with --open-tenders")
        results = search_open_tenders(
            args.database,
            as_of=args.as_of,
            evidence_root=args.evidence_root,
            query=args.query,
            procuring_entity=args.procuring_entity,
            procurement_category=args.category,
            limit=args.limit,
            offset=args.offset,
        )
    else:
        if args.as_of:
            parser.error("--as-of requires --open-tenders")
        results = search_tenders(
            args.database,
            query=args.query,
            evidence_root=args.evidence_root,
            procuring_entity=args.procuring_entity,
            procurement_category=args.category,
            close_before=args.close_before,
            include_history=args.include_history,
            limit=args.limit,
            offset=args.offset,
        )

    if args.output == "-":
        count = write_tender_report(results, sys.stdout)
        print(f"\n# Exported {count} tender observations.", file=sys.stderr)
        return 0

    destination = Path(args.output)
    with destination.open("x", newline="", encoding="utf-8") as output:
        count = write_tender_report(results, output)

    print(f"Exported {count} tender observations to {destination}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
