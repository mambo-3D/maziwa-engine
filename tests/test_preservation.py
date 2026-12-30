
"""Tests for Maziwa's evidence preservation system."""

# Import hashlib so tests can independently calculate SHA-256 hashes.
import hashlib

# Import Path for safe filesystem path handling.
from pathlib import Path

# Import pytest for temporary directories and test assertions.
import pytest

# Import the component we want to test.
from maziwa.preservation.store import EvidenceStore


def test_first_preservation(tmp_path):
    """A new document should be stored exactly once."""

    # Create a fictional source document inside pytest's temporary directory.
    source = tmp_path / "notice.txt"

    # Write known content into the source document.
    source.write_text("Fictional Maziwa test document.", encoding="utf-8")

    # Create an isolated evidence storage directory.
    store = EvidenceStore(tmp_path / "evidence")

    # Ask Maziwa to preserve the source document.
    result = store.preserve(source)

    # A newly stored document must not be marked as a duplicate.
    assert result.duplicate is False

    # The preserved evidence object must exist.
    assert result.storage_path.is_file()

    # The preserved document must have the same bytes as the source.
    assert result.storage_path.read_bytes() == source.read_bytes()


def test_duplicate_detection(tmp_path):
    """Preserving identical content twice should detect a duplicate."""

    # Create the fictional source document.
    source = tmp_path / "notice.txt"

    # Write the document's content.
    source.write_text("Same content.", encoding="utf-8")

    # Create an isolated evidence store.
    store = EvidenceStore(tmp_path / "evidence")

    # Preserve the document for the first time.
    first = store.preserve(source)

    # Preserve the same document again.
    second = store.preserve(source)

    # The first operation should create a new evidence object.
    assert first.duplicate is False

    # The second operation should identify the existing object.
    assert second.duplicate is True

    # Both operations must identify identical content.
    assert first.sha256 == second.sha256

    # Both operations must point to the same stored object.
    assert first.storage_path == second.storage_path


def test_hash_matches_independent_calculation(tmp_path):
    """The stored fingerprint must match an independent calculation."""

    # Create a source document.
    source = tmp_path / "notice.txt"

    # Write known document content.
    source.write_bytes(b"Maziwa integrity test.")

    # Create an evidence store.
    store = EvidenceStore(tmp_path / "evidence")

    # Preserve the document.
    result = store.preserve(source)

    # Independently calculate the expected SHA-256 hash.
    expected_hash = hashlib.sha256(source.read_bytes()).hexdigest()

    # Compare Maziwa's fingerprint with the independent result.
    assert result.sha256 == expected_hash


def test_corrupted_existing_evidence_is_rejected(tmp_path):
    """Existing evidence with changed content must be rejected."""

    # Create the original source document.
    source = tmp_path / "notice.txt"

    # Write the original content.
    source.write_text("Original evidence.", encoding="utf-8")

    # Create the evidence store.
    store = EvidenceStore(tmp_path / "evidence")

    # Preserve the original document.
    result = store.preserve(source)

    # Simulate corruption of the stored evidence.
    result.storage_path.write_text("Changed evidence.", encoding="utf-8")

    # Attempting to preserve the same source must detect corruption.
    with pytest.raises(ValueError, match="integrity verification"):
        store.preserve(source)



def test_interrupted_staging_write_does_not_publish_partial_object_and_retry_succeeds(
    tmp_path, monkeypatch
):
    """A failed source read must leave no partial canonical object."""

    source = tmp_path / "notice.txt"
    source.write_bytes(b"A larger fictional evidence document for interruption testing.")
    evidence_root = tmp_path / "evidence"
    store = EvidenceStore(evidence_root)

    real_open = Path.open

    class InterruptingReader:
        """Return a small prefix, then simulate an interrupted source read."""

        def __init__(self, stream):
            self.stream = stream
            self.read_count = 0

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            self.stream.close()

        def read(self, size=-1):
            if self.read_count:
                raise OSError("simulated source read interruption")

            self.read_count += 1
            return self.stream.read(min(size, 8) if size >= 0 else 8)

    def interrupted_open(path, mode="r", *args, **kwargs):
        stream = real_open(path, mode, *args, **kwargs)
        if path == source and mode == "rb":
            return InterruptingReader(stream)
        return stream

    # Interrupt the source stream after a partial read.
    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", interrupted_open)
        with pytest.raises(OSError, match="simulated source read interruption"):
            store.preserve(source)

    expected_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    destination = (
        evidence_root
        / "sha256"
        / expected_hash[:2]
        / expected_hash[2:4]
        / expected_hash
    )

    # The interrupted bytes must not occupy the content-addressed pathname.
    assert not destination.exists()
    assert list((evidence_root / ".staging").iterdir()) == []

    # A normal retry must publish a complete, verifiable object.
    result = store.preserve(source)
    assert result.storage_path == destination
    assert result.storage_path.read_bytes() == source.read_bytes()
    assert result.sha256 == expected_hash
    assert result.size_bytes == len(source.read_bytes())
    assert result.duplicate is False
    assert list((evidence_root / ".staging").iterdir()) == []
