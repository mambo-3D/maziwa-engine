"""
Maziwa Intelligence Engine
Deadline Alert Review Log

Human review actions are appended to the V6 database. Review history is never
updated or deleted; the most recent action determines the current alert state.
"""

from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3


VALID_REVIEW_STATUSES = {"acknowledged", "dismissed", "reopened"}


def record_deadline_alert_review(
    database_path: Path,
    *,
    event_key: str,
    review_status: str,
    reviewer: str,
    review_note: str | None = None,
) -> int:
    """
    Append one review decision and return its review ID.

    Use the event key returned by search_tenders(). Reopening an event appends
    a new decision and makes that alert pending again without changing history.
    """
    database_path = Path(database_path)

    if not database_path.is_file():
        raise FileNotFoundError(database_path)

    if not isinstance(event_key, str) or re.fullmatch(
        r"[0-9a-f]{64}", event_key
    ) is None:
        raise ValueError("event_key must be a lowercase SHA-256 hex digest")

    if review_status not in VALID_REVIEW_STATUSES:
        raise ValueError(
            "review_status must be acknowledged, dismissed or reopened"
        )

    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("reviewer must be non-empty text")

    if review_note is not None and not isinstance(review_note, str):
        raise ValueError("review_note must be text or None")

    note = review_note.strip() if review_note is not None else None
    note = note or None

    uri = f"{database_path.resolve().as_uri()}?mode=rw"
    connection = sqlite3.connect(uri, uri=True, timeout=10)

    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != 6:
            raise RuntimeError(
                f"Deadline review requires V6 storage; found version {version}"
            )

        from maziwa.preservation.record_integrity import (
            append_record_fingerprint,
            verify_record_integrity,
        )
        connection.execute("BEGIN IMMEDIATE")
        integrity_state = verify_record_integrity(connection)
        if not integrity_state["ok"]:
            raise RuntimeError(
                "Refusing deadline review because the existing record-integrity "
                f"ledger is invalid: {integrity_state}"
            )

        cursor = connection.execute(
            """
            INSERT INTO deadline_alert_reviews (
                event_key,
                review_status,
                reviewer,
                review_note,
                reviewed_at_utc
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                event_key,
                review_status,
                reviewer.strip(),
                note,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        review_id = cursor.lastrowid
        append_record_fingerprint(
            connection,
            "deadline_alert_reviews",
            review_id,
        )
        connection.commit()
        return review_id

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()
