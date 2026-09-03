"""Tests for canonical upload storage root resolution."""

from pathlib import Path

from app.services.upload_storage import (
    DEFAULT_UPLOAD_STORAGE_DIR,
    resolve_upload_storage_dir,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_defaults_to_canonical_root_when_unset(monkeypatch):
    monkeypatch.delenv("UPLOAD_STORAGE_DIR", raising=False)

    assert resolve_upload_storage_dir() == DEFAULT_UPLOAD_STORAGE_DIR
    assert DEFAULT_UPLOAD_STORAGE_DIR == BACKEND_DIR / "storage" / "uploads"


def test_absolute_override_is_used_verbatim(monkeypatch, tmp_path):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))

    assert resolve_upload_storage_dir() == tmp_path


def test_relative_override_resolves_under_backend(monkeypatch):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", "./storage/uploads")

    assert resolve_upload_storage_dir() == (BACKEND_DIR / "storage/uploads").resolve()
