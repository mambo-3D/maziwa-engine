"""Read-only verification of content-addressed evidence objects."""

from __future__ import annotations

import hashlib
import re
import stat
from pathlib import Path


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def verify_evidence_object(
    evidence_root: Path,
    digest: str,
    expected_size_bytes: int,
) -> str:
    """
    Verify one registered object without following symlinks in its store path.

    Returns VERIFIED, MISSING, CORRUPT, SIZE_MISMATCH, INVALID_PATH,
    INVALID_RECORD, or UNREADABLE.
    """
    if (
        not isinstance(digest, str)
        or not _SHA256_RE.fullmatch(digest)
        or isinstance(expected_size_bytes, bool)
        or not isinstance(expected_size_bytes, int)
        or expected_size_bytes < 0
    ):
        return "INVALID_RECORD"

    root = Path(evidence_root).expanduser().resolve()
    directory = root

    # Reject symlinked path components instead of traversing outside the store.
    for component in ("sha256", digest[:2], digest[2:4]):
        directory = directory / component
        try:
            mode = directory.lstat().st_mode
        except FileNotFoundError:
            return "MISSING"
        except OSError:
            return "UNREADABLE"

        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            return "INVALID_PATH"

    path = directory / digest
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return "MISSING"
    except OSError:
        return "UNREADABLE"

    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        return "INVALID_PATH"

    digest_builder = hashlib.sha256()
    actual_size = 0

    try:
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest_builder.update(chunk)
                actual_size += len(chunk)
    except OSError:
        return "UNREADABLE"

    if digest_builder.hexdigest() != digest:
        return "CORRUPT"
    if actual_size != expected_size_bytes:
        return "SIZE_MISMATCH"

    return "VERIFIED"
