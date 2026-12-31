"""
Prepare a representative, unlabelled review sample from an authorized workbook.

Sampling happens before applying the road-work classifier. The workbook itself
is never copied into the repository or uploaded by this command.
"""

from __future__ import annotations

import csv
from hashlib import sha256
from pathlib import Path
import random
import re
from typing import Any

from openpyxl import load_workbook

from maziwa.reporting.csv_export import _spreadsheet_safe


REVIEW_COLUMNS = (
    "record_id",
    "title",
    "gold_label",
    "split",
    "cohort",
    "source_group",
    "procuring_entity",
    "source_reference",
    "label_basis",
    "reviewer",
    "reviewed_at_utc",
    "review_status",
    "notes",
)

REQUIRED_WORKBOOK_COLUMNS = (
    "tender_ref",
    "title",
    "Pe",
    "Procurement Category",
)


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalise_reference(value: Any) -> str:
    text = str(value or "").strip().casefold()
    return re.sub(r"\s+", "", text)


def _normalise_entity(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def prepare_review_sample(
    workbook_path: Path,
    output_path: Path,
    *,
    sample_groups: int = 200,
    holdout_fraction: float = 0.25,
    seed: int = 20261231,
) -> dict[str, Any]:
    """
    Sample procuring-entity/tender-reference families from all Works rows.

    A group is shared across workbooks only when both the normalized tender
    reference and normalized procuring entity match. Rows without either value
    are isolated by workbook SHA-256, worksheet and row number.
    """
    workbook_path = Path(workbook_path)
    output_path = Path(output_path)

    if not workbook_path.is_file():
        raise FileNotFoundError(workbook_path)
    if (
        isinstance(sample_groups, bool)
        or not isinstance(sample_groups, int)
        or sample_groups < 1
    ):
        raise ValueError("sample_groups must be a positive integer.")
    if (
        isinstance(holdout_fraction, bool)
        or not isinstance(holdout_fraction, (int, float))
        or not 0 <= holdout_fraction < 0.5
    ):
        raise ValueError("holdout_fraction must be between 0 and 0.5.")
    if output_path.exists():
        raise FileExistsError(output_path)

    source_hash = _file_sha256(workbook_path)
    workbook = load_workbook(
        filename=workbook_path,
        read_only=True,
        data_only=True,
    )

    try:
        worksheet = workbook.active
        iterator = worksheet.iter_rows(values_only=True)
        header_row = next(iterator, None)
        if header_row is None:
            raise ValueError("The Excel worksheet is empty.")

        headers = [
            str(value).strip() if value is not None else ""
            for value in header_row
        ]
        duplicate_headers = sorted({
            header for header in headers
            if header and headers.count(header) > 1
        })
        if duplicate_headers:
            raise ValueError(f"Duplicate Excel columns: {duplicate_headers}")

        missing = [
            column for column in REQUIRED_WORKBOOK_COLUMNS
            if column not in headers
        ]
        if missing:
            raise ValueError(f"Missing Excel columns: {missing}")

        positions = {column: headers.index(column) for column in headers}
        groups: dict[str, list[dict[str, Any]]] = {}

        for row_number, row in enumerate(iterator, start=2):
            if not row or not any(value is not None for value in row):
                continue

            category = str(
                row[positions["Procurement Category"]]
                if positions["Procurement Category"] < len(row)
                else ""
            ).strip().casefold()
            if category != "works":
                continue

            title_value = (
                row[positions["title"]]
                if positions["title"] < len(row) else None
            )
            title = str(title_value or "").strip()
            if not title:
                continue

            tender_ref_value = (
                row[positions["tender_ref"]]
                if positions["tender_ref"] < len(row) else None
            )
            tender_ref = str(tender_ref_value or "").strip()
            normalized_ref = _normalise_reference(tender_ref)

            entity_value = (
                row[positions["Pe"]]
                if positions["Pe"] < len(row) else None
            )
            entity = str(entity_value or "").strip()
            normalized_entity = _normalise_entity(entity)

            if normalized_ref and normalized_entity:
                group_material = (
                    f"entity:{normalized_entity}\x1ftender-ref:{normalized_ref}"
                )
            else:
                # Missing identity fields cannot safely link records across
                # workbooks or even within one workbook.
                group_material = (
                    f"isolated:{source_hash}:{worksheet.title}:{row_number}"
                )

            source_group = sha256(
                group_material.encode("utf-8")
            ).hexdigest()[:20]

            record_id = sha256(
                f"{source_hash}:{worksheet.title}:{row_number}".encode("utf-8")
            ).hexdigest()[:20]

            groups.setdefault(source_group, []).append({
                "record_id": record_id,
                "title": title,
                "source_group": source_group,
                "procuring_entity": entity,
                "source_reference": (
                    f"{workbook_path.name}#sheet={worksheet.title}&row={row_number}"
                ),
                "tender_ref": tender_ref,
                "source_row": row_number,
            })

    finally:
        workbook.close()

    if not groups:
        raise ValueError("No non-empty Works tender rows were found.")

    rng = random.Random(seed)
    group_ids = list(groups)
    rng.shuffle(group_ids)
    selected_ids = group_ids[:min(sample_groups, len(group_ids))]

    holdout_count = 0
    if len(selected_ids) >= 2 and holdout_fraction > 0:
        holdout_count = max(1, round(len(selected_ids) * holdout_fraction))
        holdout_count = min(holdout_count, len(selected_ids) - 1)

    holdout_ids = set(selected_ids[:holdout_count])
    split_by_group = {
        group_id: (
            "holdout" if group_id in holdout_ids else "development"
        )
        for group_id in selected_ids
    }

    sampled_rows = [
        row
        for group_id in selected_ids
        for row in groups[group_id]
    ]
    sampled_rows.sort(key=lambda row: (row["source_group"], row["source_row"]))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("x", newline="", encoding="utf-8") as destination:
        writer = csv.DictWriter(destination, fieldnames=REVIEW_COLUMNS)
        writer.writeheader()
        for row in sampled_rows:
            output_row = {
                "record_id": row["record_id"],
                "title": row["title"],
                "gold_label": "",
                "split": split_by_group[row["source_group"]],
                "cohort": "REPRESENTATIVE",
                "source_group": row["source_group"],
                "procuring_entity": row["procuring_entity"],
                "source_reference": row["source_reference"],
                "label_basis": "",
                "reviewer": "",
                "reviewed_at_utc": "",
                "review_status": "PENDING",
                "notes": "",
            }
            writer.writerow({
                column: _spreadsheet_safe(value)
                for column, value in output_row.items()
            })

    return {
        "output": str(output_path),
        "source_filename": workbook_path.name,
        "source_sha256": source_hash,
        "seed": seed,
        "requested_groups": sample_groups,
        "available_groups": len(groups),
        "selected_groups": len(selected_ids),
        "sampled_rows": len(sampled_rows),
        "development_groups": len(selected_ids) - holdout_count,
        "holdout_groups": holdout_count,
        "development_rows": sum(
            split_by_group[row["source_group"]] == "development"
            for row in sampled_rows
        ),
        "holdout_rows": sum(
            split_by_group[row["source_group"]] == "holdout"
            for row in sampled_rows
        ),
        "cohort": "REPRESENTATIVE",
        "note": (
            "Rows are PENDING and are not evaluated until manually reviewed. "
            "The sampler did not use classifier predictions."
        ),
    }
