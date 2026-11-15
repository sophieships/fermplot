"""The public intake file set keeps only downloads that match their ledger entry."""

from pathlib import Path

import pytest

from app.core.digests import sha256_hex
from scripts.intake_public_set import Refused, Sample, fetch, read_ledger


def _sample(source: Path, *, sha256: str, size: int) -> Sample:
    return Sample(
        file="deposit/export.csv",
        licence="CC0-1.0",
        source_url=source.as_uri(),
        deposit="example deposit",
        bytes=size,
        sha256=sha256,
    )


def test_a_download_matching_the_ledger_is_kept(tmp_path: Path) -> None:
    """A file whose size and SHA-256 match lands at its ledger name."""
    source = tmp_path / "source.csv"
    source.write_bytes(b"Time (h),pH\r\n0.0,7.0\r\n")
    sample = _sample(source, sha256=sha256_hex(source.read_bytes()), size=source.stat().st_size)

    kept = fetch(sample, tmp_path / "downloads")

    assert kept == tmp_path / "downloads" / "deposit" / "export.csv"
    assert kept.read_bytes() == source.read_bytes()


def test_a_download_whose_digest_differs_is_refused_and_deleted(tmp_path: Path) -> None:
    """A file whose SHA-256 differs from the ledger's is refused and nothing is left behind."""
    source = tmp_path / "source.csv"
    source.write_bytes(b"Time (h),pH\r\n0.0,7.0\r\n")
    sample = _sample(source, sha256=sha256_hex(b"other bytes"), size=source.stat().st_size)

    with pytest.raises(Refused):
        fetch(sample, tmp_path / "downloads")

    assert [path for path in (tmp_path / "downloads").rglob("*") if path.is_file()] == []


def test_a_ledger_name_outside_the_download_directory_is_rejected(tmp_path: Path) -> None:
    """A ledger entry whose file name climbs out of the download directory is rejected."""
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(
        '{"file": "../escape.csv", "licence": "MIT", "source_url": "https://example.org/a",'
        ' "deposit": "d", "bytes": 1, "sha256": "00"}\n'
    )

    with pytest.raises(ValueError, match="leaves the download directory"):
        read_ledger(ledger)
