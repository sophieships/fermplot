"""Durable source-artifact paths shared by HTTP uploads and operator loaders."""

from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
UPLOAD_STORAGE_DIR = BACKEND_DIR / "storage" / "uploads"

MAX_FILE_SIZE = 50 * 1024 * 1024


def resolve_upload_storage_dir() -> Path:
    """Resolve configured upload storage without creating filesystem state."""
    configured_dir = os.getenv("UPLOAD_STORAGE_DIR")
    if configured_dir is None or configured_dir == "":
        return UPLOAD_STORAGE_DIR
    storage_dir = Path(configured_dir)
    if storage_dir.is_absolute():
        return storage_dir
    return (BACKEND_DIR / storage_dir).resolve()


def resolve_upload_path(relative_path: str, *, storage_root: Path | None = None) -> Path:
    """Resolve a database-relative upload path inside the configured root."""
    path = Path(relative_path)
    if path.is_absolute():
        raise ValueError(f"upload path must be relative: {relative_path}")
    root = (storage_root or resolve_upload_storage_dir()).resolve()
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"upload path escapes configured storage: {relative_path}")
    return resolved


def build_durable_upload_path(
    owner_key: str,
    filename: str,
    *,
    storage_root: Path | None = None,
    create: bool = True,
) -> Path:
    """Build the per-owner directory path used for retained source artifacts.

    Raises:
        ValueError: The filename is empty or carries a path separator.
    """
    safe_name = Path(filename).name
    if safe_name != filename or not safe_name:
        raise ValueError(f"unsafe upload filename: {filename}")
    root = (storage_root or resolve_upload_storage_dir()).resolve()
    storage_dir = resolve_upload_path(owner_key, storage_root=root)
    if create:
        storage_dir.mkdir(parents=True, exist_ok=True)
    return storage_dir / safe_name
