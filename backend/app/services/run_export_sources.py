"""The source files a run export bundle carries, the ones it cannot, and what read them."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import DataSource, Run, UploadedFile
from app.services.source_profile_references import profile_reference, profiled_revisions

logger = logging.getLogger(__name__)

SOURCES_PREFIX = "sources/"
MISSING_SOURCE_FILE = "no stored file at the recorded path"
NO_SOURCE_PATH = "no durable path recorded for the upload"
UNSAFE_SOURCE_PATH = "recorded path resolves outside the upload storage root"
NO_DURABLE_UPLOAD = "data source has no retained upload"
_NOT_PROFILED: dict[str, Any] = {"sheet": None, "source_profile": None}
_CONTROL_OR_SEPARATOR = re.compile(r"[\\\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Source:
    """One durable upload selected for the ``sources/`` bundle directory.

    ``read_under`` holds the ``sheet`` and ``source_profile`` the source was read under.
    """

    member: str
    filename: str
    data_source_id: str
    read_under: dict[str, Any]
    path: Path
    checksum: str | None


@dataclass(frozen=True)
class SourceSelection:
    """Uploads the bundle carries, and the ones it cannot, with reasons."""

    included: list[Source]
    omitted: list[dict[str, Any]]


def resolve_sources(db: Session, run: Run) -> SourceSelection:
    """Split the run's data sources into files the bundle carries and reasons."""
    included: list[Source] = []
    omitted: list[dict[str, Any]] = []
    used: set[str] = set()
    sources = _data_source_uploads(db, run)
    profiled = _read_under(db, (data_source for data_source, _ in sources))
    for data_source, uploaded in sources:
        read_under = profiled.get(data_source.source_profile_revision_id, _NOT_PROFILED)
        path, reason = _source_status(uploaded)
        if uploaded is None or path is None:
            omitted.append(
                {
                    "filename": uploaded.filename if uploaded is not None else "",
                    "data_source_id": str(data_source.id),
                    **read_under,
                    "source_type": data_source.source_type,
                    "reason": reason or NO_DURABLE_UPLOAD,
                }
            )
            logger.warning(
                "Run export omitted a source file",
                extra={
                    "run_id": str(run.id),
                    "data_source_id": str(data_source.id),
                    "reason": reason or NO_DURABLE_UPLOAD,
                },
            )
            continue
        included.append(
            Source(
                member=f"{SOURCES_PREFIX}{_unique_member(used, uploaded.filename)}",
                filename=uploaded.filename,
                data_source_id=str(data_source.id),
                read_under=read_under,
                path=path,
                checksum=data_source.checksum,
            )
        )
    return SourceSelection(included=included, omitted=omitted)


def _data_source_uploads(
    db: Session,
    run: Run,
) -> list[tuple[DataSource, UploadedFile | None]]:
    """Load the run's data sources outer-joined to their upload, so sources without one show."""
    return [
        (source, upload)
        for source, upload in db.query(DataSource, UploadedFile)
        .outerjoin(UploadedFile, DataSource.uploaded_file_id == UploadedFile.id)
        .filter(DataSource.run_id == run.id)
        .order_by(DataSource.created_at, DataSource.id)
    ]


def _read_under(db: Session, data_sources: Iterable[DataSource]) -> dict[UUID, dict[str, Any]]:
    """Name the sheet and source profile revision each profiled source was read under.

    A revision reads one sheet, its layout's; a delimited layout names none.
    """
    revision_ids = {
        source.source_profile_revision_id
        for source in data_sources
        if source.source_profile_revision_id is not None
    }
    return {
        revision.id: {
            "sheet": json.loads(revision.body)["layout"]["container"].get("sheet"),
            "source_profile": profile_reference(profile, revision).model_dump(mode="json"),
        }
        for profile, revision in profiled_revisions(db, revision_ids)
    }


def _source_status(uploaded: UploadedFile | None) -> tuple[Path | None, str | None]:
    """Resolve one upload to a readable file, or say why it cannot travel."""
    if uploaded is None:
        return None, NO_DURABLE_UPLOAD
    if not uploaded.file_path:
        return None, NO_SOURCE_PATH
    # Local import keeps this service off the endpoint import path.
    from app.api.endpoints.upload import resolve_upload_path

    try:
        path = resolve_upload_path(uploaded.file_path)
    except ValueError:
        # ValueError here is a storage-root escape, not a deleted file.
        return None, UNSAFE_SOURCE_PATH
    if not path.is_file():
        return None, MISSING_SOURCE_FILE
    return path, None


def _unique_member(used: set[str], filename: str) -> str:
    """Build one safe, unique archive member name for an upload.

    Directories before a ``/`` are dropped and backslashes are replaced: some
    extractors read a backslash as a path separator and would write outside the
    extraction directory.
    """
    base = _CONTROL_OR_SEPARATOR.sub("_", Path(filename).name) or "source"
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{Path(base).stem}-{suffix}{Path(base).suffix}"
        suffix += 1
    used.add(candidate)
    return candidate
