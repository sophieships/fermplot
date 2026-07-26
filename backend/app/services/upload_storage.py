"""Durable source-artifact paths shared by HTTP uploads and operator loaders."""

from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_UPLOAD_STORAGE_DIR = BACKEND_DIR / "storage" / "uploads"


def resolve_upload_storage_dir() -> Path:
    """Resolve configured upload storage without creating filesystem state."""
    configured_dir = os.getenv("UPLOAD_STORAGE_DIR")
    if not configured_dir and os.getenv("UPLOAD_DIR"):
        # UPLOAD_DIR was a silent fallback: it relocated durable sources away from
        # the canonical root, and reset then could not find their markers to clean
        # up. Refuse rather than resolve a root the operator did not intend.
        raise RuntimeError(
            "UPLOAD_DIR is no longer supported; rename it to UPLOAD_STORAGE_DIR. "
            f"Durable upload sources belong under {DEFAULT_UPLOAD_STORAGE_DIR}."
        )
    if not configured_dir:
        return DEFAULT_UPLOAD_STORAGE_DIR
    storage_dir = Path(configured_dir)
    if storage_dir.is_absolute():
        return storage_dir
    return (BACKEND_DIR / storage_dir).resolve()


def resolve_upload_path(relative_path: str, *, storage_root: Path | None = None) -> Path:
    """Resolve a database-relative upload path inside the configured root."""
    root = (storage_root or resolve_upload_storage_dir()).resolve()
    resolved = (root / relative_path).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"upload path escapes configured storage: {relative_path}")
    return resolved


def build_durable_upload_path(
    data_source_id: str,
    filename: str,
    *,
    storage_root: Path | None = None,
    create: bool = True,
) -> Path:
    """Build the per-data-source path used for retained source artifacts."""
    safe_name = Path(filename).name
    if safe_name != filename or not safe_name:
        raise ValueError(f"unsafe upload filename: {filename}")
    root = (storage_root or resolve_upload_storage_dir()).resolve()
    storage_dir = resolve_upload_path(data_source_id, storage_root=root)
    if create:
        storage_dir.mkdir(parents=True, exist_ok=True)
    return storage_dir / safe_name
