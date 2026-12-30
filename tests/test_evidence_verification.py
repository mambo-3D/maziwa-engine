"""Tests for report-time evidence object verification."""

import hashlib

from maziwa.preservation.verification import verify_evidence_object


def _store_object(root, content):
    digest = hashlib.sha256(content).hexdigest()
    path = root / "sha256" / digest[:2] / digest[2:4] / digest
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    return digest, path


def test_verify_evidence_object_accepts_matching_bytes(tmp_path):
    root = tmp_path / "evidence"
    content = b"verified fictional evidence"
    digest, _ = _store_object(root, content)
    assert verify_evidence_object(root, digest, len(content)) == "VERIFIED"


def test_verify_evidence_object_reports_missing_object(tmp_path):
    assert verify_evidence_object(tmp_path / "evidence", "a" * 64, 10) == "MISSING"


def test_verify_evidence_object_reports_corrupt_bytes(tmp_path):
    root = tmp_path / "evidence"
    digest, path = _store_object(root, b"original evidence")
    path.write_bytes(b"changed evidence")
    assert verify_evidence_object(root, digest, len(b"original evidence")) == "CORRUPT"


def test_verify_evidence_object_reports_size_mismatch(tmp_path):
    root = tmp_path / "evidence"
    content = b"correct bytes"
    digest, _ = _store_object(root, content)
    assert verify_evidence_object(root, digest, len(content) + 1) == "SIZE_MISMATCH"


def test_verify_evidence_object_rejects_symlinked_object(tmp_path):
    root = tmp_path / "evidence"
    content = b"symlink target"
    digest, path = _store_object(root, content)
    external = tmp_path / "external"
    external.write_bytes(content)
    path.unlink()
    path.symlink_to(external)
    assert verify_evidence_object(root, digest, len(content)) == "INVALID_PATH"
