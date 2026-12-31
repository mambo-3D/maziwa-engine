"""Report possible punctuation/Unicode procuring-entity aliases for review."""

from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import unicodedata
from typing import Any

from openpyxl import load_workbook


REQUIRED_COLUMNS = ("tender_ref", "title", "Pe", "Procurement Category")


def _normalise_reference(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"\s+", "", text)


def _current_entity_key(value: str) -> str:
    return " ".join(value.casefold().split())


def _alias_candidate_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(character for character in normalized if character.isalnum())


def build_entity_alias_report(workbook_paths: list[Path]) -> dict[str, Any]:
    """Find surface spelling variants for one tender reference; never merge them."""
    if not workbook_paths:
        raise ValueError("At least one source workbook is required.")

    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    input_summaries: list[dict[str, Any]] = []

    for source_path in map(Path, workbook_paths):
        if not source_path.is_file():
            raise FileNotFoundError(source_path)
        source_bytes = source_path.read_bytes()
        source_hash = sha256(source_bytes).hexdigest()
        workbook = load_workbook(
            filename=BytesIO(source_bytes), read_only=True, data_only=True
        )
        scanned_rows = 0
        try:
            worksheet = workbook.active
            iterator = worksheet.iter_rows(values_only=True)
            header_row = next(iterator, None)
            if header_row is None:
                raise ValueError(f"{source_path}: active worksheet is empty.")
            headers = [
                str(value).strip() if value is not None else ""
                for value in header_row
            ]
            duplicates = sorted({
                header for header in headers
                if header and headers.count(header) > 1
            })
            if duplicates:
                raise ValueError(f"{source_path}: duplicate columns {duplicates}.")
            missing = [column for column in REQUIRED_COLUMNS if column not in headers]
            if missing:
                raise ValueError(f"{source_path}: missing columns {missing}.")
            positions = {column: headers.index(column) for column in REQUIRED_COLUMNS}

            for row_number, row in enumerate(iterator, start=2):
                if not row or not any(value is not None for value in row):
                    continue
                category = str(
                    row[positions["Procurement Category"]]
                    if positions["Procurement Category"] < len(row) else ""
                ).strip().casefold()
                if category != "works":
                    continue
                tender_ref = str(
                    row[positions["tender_ref"]]
                    if positions["tender_ref"] < len(row) else ""
                ).strip()
                entity = str(
                    row[positions["Pe"]]
                    if positions["Pe"] < len(row) else ""
                ).strip()
                title = str(
                    row[positions["title"]]
                    if positions["title"] < len(row) else ""
                ).strip()
                reference_key = _normalise_reference(tender_ref)
                alias_key = _alias_candidate_key(entity)
                if not reference_key or not alias_key:
                    continue
                scanned_rows += 1

                bucket = buckets.setdefault((reference_key, alias_key), {
                    "normalized_tender_reference": reference_key,
                    "entity_alias_key": alias_key,
                    "spellings": {},
                })
                spelling = bucket["spellings"].setdefault(
                    _current_entity_key(entity),
                    {"procuring_entity": entity, "source_rows": []},
                )
                spelling["source_rows"].append({
                    "workbook": source_path.name,
                    "workbook_sha256": source_hash,
                    "worksheet": worksheet.title,
                    "row": row_number,
                    "title": title,
                })
        finally:
            workbook.close()

        input_summaries.append({
            "file": source_path.name,
            "sha256": source_hash,
            "eligible_works_rows_scanned": scanned_rows,
        })

    candidates = []
    for _, candidate in sorted(buckets.items()):
        if len(candidate["spellings"]) < 2:
            continue
        spellings = [
            {
                "procuring_entity": item["procuring_entity"],
                "source_rows": sorted(
                    item["source_rows"],
                    key=lambda source: (source["workbook"].casefold(), source["row"]),
                ),
            }
            for _, item in sorted(candidate["spellings"].items())
        ]
        candidates.append({
            "normalized_tender_reference": candidate["normalized_tender_reference"],
            "entity_alias_key": candidate["entity_alias_key"],
            "spellings": spellings,
            "manual_decision_required": True,
        })

    return {
        "report_format": "maziwa-procuring-entity-alias-candidates-v1",
        "status": "REVIEW_REQUIRED" if candidates else "NO_CANDIDATES_FOUND",
        "inputs": sorted(
            input_summaries,
            key=lambda item: (item["sha256"], item["file"].casefold()),
        ),
        "candidate_count": len(candidates),
        "candidates": candidates,
        "policy": {
            "candidate_rule": (
                "same normalized tender reference and same NFKC/casefold/alphanumeric "
                "entity key, but different case/whitespace-normalized entity keys"
            ),
            "automatic_merging": "never",
            "limitations": (
                "Detects punctuation/Unicode surface variants only. It does not "
                "detect semantic aliases or agency-name expansions."
            ),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Report possible procuring-entity spelling aliases for manual review."
    )
    parser.add_argument(
        "--source", action="append", required=True, dest="sources",
        help="Source procurement workbook. Repeat for each workbook.",
    )
    parser.add_argument(
        "--output", required=True,
        help="New JSON report path. Existing files are never overwritten.",
    )
    args = parser.parse_args(argv)

    try:
        output = Path(args.output)
        report = build_entity_alias_report([Path(value) for value in args.sources])
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as destination:
            json.dump(report, destination, indent=2, ensure_ascii=False, sort_keys=True)
            destination.write("\n")
    except (FileNotFoundError, FileExistsError, ValueError, OSError) as error:
        parser.exit(2, f"ALIAS REPORT FAILED: {error}\n")

    print(json.dumps({
        "status": report["status"],
        "candidate_count": report["candidate_count"],
        "output": str(output),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
