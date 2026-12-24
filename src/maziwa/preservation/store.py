
"""
Maziwa Intelligence Engine
Evidence Preservation Module

Purpose:
    Preserve original documents using SHA-256 content addressing.

Rules:
    1. Never modify the original input.
    2. Never overwrite existing evidence.
    3. Identify documents using SHA-256.
    4. Store evidence separately from extracted information.
"""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import shutil


@dataclass(frozen=True)
class StoredEvidence:
    """Metadata describing a preserved document."""

    sha256: str
    storage_path: Path
    original_filename: str
    size_bytes: int
    duplicate: bool


class EvidenceStore:
    """Content-addressed evidence storage."""

    def __init__(self, root: Path):
        self.root = Path(root)

    @staticmethod
    def calculate_hash(file_path: Path) -> str:
        """Calculate SHA-256 without loading the whole file."""

        digest = sha256()

        with Path(file_path).open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)

        return digest.hexdigest()

    def preserve(self, source_path: Path) -> StoredEvidence:
        """Preserve a document without overwriting existing evidence."""

        source_path = Path(source_path)

        if not source_path.is_file():
            raise FileNotFoundError(source_path)

        document_hash = self.calculate_hash(source_path)

        # Organize storage by the first four hash characters.
        destination = (
            self.root
            / "sha256"
            / document_hash[:2]
            / document_hash[2:4]
            / document_hash
        )

        destination.parent.mkdir(parents=True, exist_ok=True)

        duplicate = destination.exists()

        if duplicate:
            # Never silently trust an existing stored object.
            existing_hash = self.calculate_hash(destination)

            if existing_hash != document_hash:
                raise ValueError(
                    "Existing evidence failed integrity verification."
                )
        else:
            # Exclusive creation prevents accidental overwriting.
            with source_path.open("rb") as source:
                with destination.open("xb") as target:
                    shutil.copyfileobj(source, target)

            # Verify the preserved copy.
            stored_hash = self.calculate_hash(destination)

            if stored_hash != document_hash:
                destination.unlink(missing_ok=True)
                raise ValueError("Evidence verification failed after storage.")

        return StoredEvidence(
            sha256=document_hash,
            storage_path=destination,
            original_filename=source_path.name,
            size_bytes=source_path.stat().st_size,
            duplicate=duplicate,
        )
