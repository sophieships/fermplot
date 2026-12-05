"""Plan, write and reconcile the retained files of a corpus run's data source."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_SPACED, canonical_bytes, sha256_hex
from app.db.corpus.assays import assay_artifact_name
from app.models.domain import DataSource, UploadedFile
from app.services.retained_storage import (
    RetainedStorageError,
    assert_retained_paths_unpinned,
    retained_file_exclusion,
)
from app.services.upload_storage import build_durable_upload_path, resolve_upload_path

SOURCE_IDENTITY_MARKER = ".fermplot-source.json"


@dataclass
class SourceWrite:
    """The retained artifacts one entry writes into a source directory under one admission."""

    source_id: UUID
    directory: Path
    paths: tuple[Path, ...]
    max_bytes: int
    reservation_id: UUID | None = None


def source_identity(data_source_id: UUID, workspace_id: UUID) -> bytes:
    """The identity marker bytes that tie a retained source directory to its workspace."""
    return (
        canonical_bytes(
            {"data_source_id": str(data_source_id), "workspace_id": str(workspace_id)},
            ASCII_SPACED,
        )
        + b"\n"
    )


def copy_retained_artifact(
    source_path: Path,
    data_source_id: UUID,
    *,
    storage_root: Path,
) -> Path:
    """Copy one manifest artifact into the source's retained directory, replacing it atomically."""
    destination = build_durable_upload_path(
        str(data_source_id),
        source_path.name,
        storage_root=storage_root,
    )
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    shutil.copy2(source_path, temporary)
    temporary.replace(destination)
    return destination


def changed_artifacts(
    source_id: UUID,
    workspace_id: UUID,
    csv_path: Path,
    truth_path: Path | None,
    entry: dict[str, Any],
    *,
    assay_csv: bytes | None,
    storage_root: Path,
) -> SourceWrite | None:
    """Plan the retained artifacts whose bytes differ from the manifest; None when none do."""
    directory = resolve_upload_path(str(source_id), storage_root=storage_root)
    identity = source_identity(source_id, workspace_id)
    expected = [(csv_path.name, entry["csv_sha256"], csv_path.stat().st_size)]
    if truth_path is not None:
        expected.append((truth_path.name, entry["truth_sha256"], truth_path.stat().st_size))
    if assay_csv is not None:
        expected.append((assay_artifact_name(csv_path), sha256_hex(assay_csv), len(assay_csv)))
    changed: list[tuple[Path, int]] = []
    for name, digest, size in expected:
        retained = build_durable_upload_path(
            str(source_id), name, storage_root=storage_root, create=False
        )
        if not (retained.is_file() and sha256_hex(retained.read_bytes()) == digest):
            changed.append((retained, size))
    marker = directory / SOURCE_IDENTITY_MARKER
    if not (marker.is_file() and marker.read_bytes() == identity):
        changed.append((marker, len(identity)))
    if not changed:
        return None
    return SourceWrite(
        source_id=source_id,
        directory=directory,
        paths=tuple(path for path, _ in changed),
        max_bytes=sum(size for _, size in changed),
    )


def write_retained_source_identity(
    data_source_id: UUID,
    workspace_id: UUID,
    *,
    storage_root: Path,
) -> None:
    """Leave enough identity to reconcile files after a database-first reset."""
    directory = resolve_upload_path(str(data_source_id), storage_root=storage_root)
    identity_path = directory / SOURCE_IDENTITY_MARKER
    temporary = identity_path.with_suffix(".tmp")
    temporary.write_bytes(source_identity(data_source_id, workspace_id))
    temporary.replace(identity_path)


def _marked_orphan_source(directory: Path, workspace_id: UUID, warnings: list[str]) -> UUID | None:
    """The data source a marker names, when it belongs to this workspace and directory."""
    raw = None
    try:
        raw = (directory / SOURCE_IDENTITY_MARKER).read_text()
        identity = json.loads(raw)
        identity_workspace_id = UUID(identity["workspace_id"])
        if identity_workspace_id != workspace_id:
            return None
        data_source_id = UUID(identity["data_source_id"])
    except FileNotFoundError:
        return None
    except (
        KeyError,
        OSError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
    ) as exc:
        content = f" {raw[:200]!r}" if raw is not None else ""
        message = f"{directory}: rejected source marker{content}: {exc}"
        if message not in warnings:
            warnings.append(message)
        return None
    if directory.name != str(data_source_id):
        return None
    return data_source_id


def remove_orphaned_retained_sources(
    db: Session,
    workspace_id: UUID,
    *,
    storage_root: Path,
    warnings: list[str],
) -> None:
    """Remove identity-marked source directories with no committed DB row.

    A directory another writer holds, or one a manifest pins, is left in place.
    """
    if not storage_root.is_dir():
        return
    for directory in storage_root.iterdir():
        if (
            not directory.is_dir()
            or _marked_orphan_source(directory, workspace_id, warnings) is None
        ):
            continue
        try:
            with retained_file_exclusion(storage_root, (directory,)):
                data_source_id = _marked_orphan_source(directory, workspace_id, warnings)
                if data_source_id is None or db.get(DataSource, data_source_id) is not None:
                    continue
                if (
                    db.scalar(
                        select(UploadedFile.id)
                        .where(
                            UploadedFile.file_path.startswith(f"{data_source_id}/", autoescape=True)
                        )
                        .limit(1)
                    )
                    is not None
                ):
                    continue
                assert_retained_paths_unpinned(db, storage_root=storage_root, paths=(directory,))
                shutil.rmtree(directory)
        except RetainedStorageError as exc:
            if exc.code not in {"retained_storage_busy", "retained_evidence_pinned"}:
                raise
