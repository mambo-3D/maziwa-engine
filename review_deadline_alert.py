"""
Append a human review decision for a Maziwa deadline-change alert.

Example:
    python review_deadline_alert.py --database data/maziwa.db \
        --event-key <sha256-from-report> --status acknowledged \
        --reviewer "reviewer-id" --note "Verified against official addendum"
"""

import argparse
from pathlib import Path

from maziwa.reporting.deadline_reviews import record_deadline_alert_review


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Append a review decision to a deadline alert."
    )
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--event-key", required=True)
    parser.add_argument(
        "--status",
        choices=("acknowledged", "dismissed", "reopened"),
        required=True,
    )
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--note")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    review_id = record_deadline_alert_review(
        args.database,
        event_key=args.event_key,
        review_status=args.status,
        reviewer=args.reviewer,
        review_note=args.note,
    )
    print(f"Deadline alert review recorded: {review_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
