"""Command-line entry point for a disposable legacy migration rehearsal."""

import argparse
import json
from pathlib import Path

from maziwa.ingestion.rehearsal import rehearse_legacy_migration


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Back up a V0 SQLite database and rehearse migration on the backup. "
            "The supplied source database is never migrated."
        )
    )
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--evidence-root", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    args = parser.parse_args()

    result = rehearse_legacy_migration(
        args.database,
        args.evidence_root,
        args.work_dir,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
