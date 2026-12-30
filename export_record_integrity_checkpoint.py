"""Export a detached checkpoint for a verified Maziwa V5 integrity chain."""

import argparse
import json
import sqlite3
from pathlib import Path

from maziwa.preservation.record_integrity import make_integrity_checkpoint


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export a detached SHA-256 checkpoint for the V5 record-integrity chain."
    )
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New JSON file. Existing files are never overwritten.",
    )
    args = parser.parse_args()

    database = args.database.expanduser().resolve()
    output = args.output.expanduser().resolve()
    if not database.is_file():
        raise FileNotFoundError(database)

    uri = database.as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != 5:
            raise RuntimeError(f"Checkpoint export requires V5 storage; found version {version}.")
        connection.execute("BEGIN")
        checkpoint = make_integrity_checkpoint(connection)
    finally:
        connection.close()

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(checkpoint, stream, indent=2, sort_keys=True)
        stream.write("\n")

    print(json.dumps({
        "checkpoint": str(output),
        "ledger_entry_count": checkpoint["ledger_entry_count"],
        "head_entry_sha256": checkpoint["head_entry_sha256"],
        "checkpoint_sha256": checkpoint["checkpoint_sha256"],
        "note": "Store this file separately from the database. It is not digitally signed.",
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
