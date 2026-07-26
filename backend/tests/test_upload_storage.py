"""Tests for canonical upload storage root resolution."""

from pathlib import Path

import pytest

from app.services.upload_storage import (
    DEFAULT_UPLOAD_STORAGE_DIR,
    resolve_upload_storage_dir,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_defaults_to_canonical_root_when_unset(monkeypatch):
    """Resolve the canonical root when no override is configured."""
    monkeypatch.delenv("UPLOAD_STORAGE_DIR", raising=False)
    monkeypatch.delenv("UPLOAD_DIR", raising=False)

    assert resolve_upload_storage_dir() == DEFAULT_UPLOAD_STORAGE_DIR
    assert DEFAULT_UPLOAD_STORAGE_DIR == BACKEND_DIR / "storage" / "uploads"


def test_absolute_override_is_used_verbatim(monkeypatch, tmp_path):
    """Honour an absolute UPLOAD_STORAGE_DIR without rebasing it."""
    monkeypatch.delenv("UPLOAD_DIR", raising=False)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))

    assert resolve_upload_storage_dir() == tmp_path


def test_relative_override_resolves_under_backend(monkeypatch):
    """Resolve a relative UPLOAD_STORAGE_DIR against the backend directory."""
    monkeypatch.delenv("UPLOAD_DIR", raising=False)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", "./storage/uploads")

    assert resolve_upload_storage_dir() == (BACKEND_DIR / "storage/uploads").resolve()


def test_legacy_upload_dir_alone_is_refused(monkeypatch, tmp_path):
    """Refuse the retired UPLOAD_DIR name instead of silently relocating sources.

    The alias used to win when UPLOAD_STORAGE_DIR was unset, which moved durable
    sources off the canonical root and left reset unable to find their markers.
    """
    monkeypatch.delenv("UPLOAD_STORAGE_DIR", raising=False)
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))

    with pytest.raises(RuntimeError, match="UPLOAD_DIR is no longer supported"):
        resolve_upload_storage_dir()


def test_canonical_name_wins_over_stale_legacy_value(monkeypatch, tmp_path):
    """Use UPLOAD_STORAGE_DIR and ignore a leftover UPLOAD_DIR in the same env."""
    stale = tmp_path / "legacy"
    canonical = tmp_path / "canonical"
    monkeypatch.setenv("UPLOAD_DIR", str(stale))
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(canonical))

    assert resolve_upload_storage_dir() == canonical
