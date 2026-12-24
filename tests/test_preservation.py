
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
