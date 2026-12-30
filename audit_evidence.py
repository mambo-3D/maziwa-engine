"""Command-line entry point for the read-only evidence integrity audit."""

import argparse
import json
from pathlib import Path

from maziwa.preservation.audit import audit_evidence


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify V4 source fingerprints against preserved evidence bytes."
    )
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    args = parser.parse_args()

    result = audit_evidence(args.database, args.evidence_root)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
