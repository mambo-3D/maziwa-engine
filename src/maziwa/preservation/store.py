"""
Maziwa Intelligence Engine
Evidence Preservation Module

Purpose:
    Preserve original documents using SHA-256 content addressing.

Rules:
    1. Never modify the original input.
    2. Never overwrite existing evidence.
    3. Identify documents using SHA-256.
    4. Stage and verify bytes before atomically publishing evidence.
    5. Store evidence separately from extracted information.
"""

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import tempfile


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

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        """Persist a newly published directory entry where supported."""

        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        directory_fd = os.open(directory, flags)

        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

    def preserve(self, source_path: Path) -> StoredEvidence:
        """Stage, verify, and atomically publish an evidence object."""

        source_path = Path(source_path)

        if not source_path.is_file():
            raise FileNotFoundError(source_path)

        # Keep temporary bytes outside sha256/ so audits see only published objects.
        staging_root = self.root / ".staging"
        staging_root.mkdir(parents=True, exist_ok=True)

        file_descriptor, temporary_name = tempfile.mkstemp(
            prefix="evidence-",
            suffix=".tmp",
            dir=staging_root,
        )
        temporary_path = Path(temporary_name)

        try:
            digest = sha256()
            size_bytes = 0

            # Stream source bytes into a private temporary file while hashing.
            with os.fdopen(file_descriptor, "wb") as target:
                with source_path.open("rb") as source:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break

                        target.write(chunk)
                        digest.update(chunk)
                        size_bytes += len(chunk)

                target.flush()
                os.fsync(target.fileno())

            document_hash = digest.hexdigest()

            # Re-read the staged file to verify what reached the filesystem.
            staged_hash = self.calculate_hash(temporary_path)
            staged_size = temporary_path.stat().st_size

            if staged_hash != document_hash or staged_size != size_bytes:
                raise ValueError(
                    "Evidence verification failed before publication."
                )

            destination = (
                self.root
                / "sha256"
                / document_hash[:2]
                / document_hash[2:4]
                / document_hash
            )
            destination.parent.mkdir(parents=True, exist_ok=True)

            try:
                # Hard-link publication is atomic and fails rather than overwriting.
                os.link(temporary_path, destination)
                duplicate = False
                self._fsync_directory(destination.parent)
            except FileExistsError:
                # A concurrent writer or earlier run may have published it first.
                if destination.is_symlink() or not destination.is_file():
                    raise ValueError(
                        "Existing evidence failed integrity verification."
                    )

                existing_hash = self.calculate_hash(destination)
                existing_size = destination.stat().st_size

                if existing_hash != document_hash or existing_size != size_bytes:
                    raise ValueError(
                        "Existing evidence failed integrity verification."
                    )

                duplicate = True

            return StoredEvidence(
                sha256=document_hash,
                storage_path=destination,
                original_filename=source_path.name,
                size_bytes=size_bytes,
                duplicate=duplicate,
            )
        finally:
            # A failed copy, verification or publication never leaves a final object.
            temporary_path.unlink(missing_ok=True)
