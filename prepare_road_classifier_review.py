"""Create a pending review sample from a local procurement workbook."""

import argparse
import json
from pathlib import Path

from maziwa.evaluation.sampling import prepare_review_sample


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Randomly sample tender-reference groups from all Works rows "
            "for manual road-classifier review."
        )
    )
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/road-classifier-reviewed.csv"),
    )
    parser.add_argument(
        "--sample-groups",
        type=int,
        default=200,
        help="Maximum tender-reference groups to sample (default: 200).",
    )
    parser.add_argument(
        "--holdout-fraction",
        type=float,
        default=0.25,
        help="Fraction of selected tender groups reserved as holdout (default: 0.25).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20261231,
        help="Random seed for reproducible sampling.",
    )
    args = parser.parse_args(argv)

    result = prepare_review_sample(
        args.source,
        args.output,
        sample_groups=args.sample_groups,
        holdout_fraction=args.holdout_fraction,
        seed=args.seed,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
