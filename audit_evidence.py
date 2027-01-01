"""Command-line entry point for the read-only evidence integrity audit."""

import argparse
import json
from pathlib import Path

from maziwa.preservation.audit import audit_evidence


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify V6 record fingerprints, the integrity chain, and source evidence bytes."
    )
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument(
        "--checkpoint",
        type=Path,
        help="Optional detached integrity checkpoint stored outside the database.",
    )
    args = parser.parse_args()

    result = audit_evidence(
        args.database,
        args.evidence_root,
        checkpoint_path=args.checkpoint,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
