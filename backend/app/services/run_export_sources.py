"""The source files a run export bundle carries, the ones it cannot, and what read them."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.domain import CurationAction, DataSource, Run, UploadedFile
from app.schemas.auth import Principal
from app.services.import_omissions import import_reports
from app.services.source_profile_references import profile_reference, profiled_revisions
from app.services.upload_storage import resolve_upload_path

logger = logging.getLogger(__name__)

SOURCES_PREFIX = "sources/"
MISSING_SOURCE_FILE = "no stored file at the recorded path"
NO_SOURCE_PATH = "no durable path recorded for the upload"
UNSAFE_SOURCE_PATH = "recorded path resolves outside the upload storage root"
NO_DURABLE_UPLOAD = "data source has no retained upload"
SHARED_UPLOAD_OUTSIDE_SCOPE = (
    "source upload is shared with runs outside this credential's allow-list"
)
_NOT_PROFILED: dict[str, Any] = {"sheet": None, "source_profile": None}
_CONTROL_OR_SEPARATOR = re.compile(r"[\\:\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Source:
    """One durable upload selected for the ``sources/`` bundle directory.

    ``read_under`` holds the ``sheet`` and ``source_profile`` the source was read under.
    """

    member: str
    filename: str
    data_source_id: str
    source_type: str
    read_under: dict[str, Any]
    path: Path
    checksum: str | None


@dataclass(frozen=True)
class SourceSelection:
    """Uploads the bundle carries, and the ones it cannot, with reasons."""

    included: list[Source]
    omitted: list[dict[str, Any]]
    reports: list[dict[str, Any]]
    clocks: list[dict[str, Any]]


def resolve_sources(
    db: Session,
    run: Run,
    *,
    member_prefix: str = SOURCES_PREFIX,
    include_files: bool = True,
    allowed_run_ids: frozenset[UUID] | None = None,
) -> SourceSelection:
    """Split the run's data sources into files the bundle carries and reasons."""
    included: list[Source] = []
    omitted: list[dict[str, Any]] = []
    used: set[str] = set()
    sources = _data_source_uploads(db, run)
    reported = []
    clocks = []
    reports = import_reports(db, (source.id for source, _ in sources))
    profiled = _read_under(db, (data_source for data_source, _ in sources))
    shared_outside = _uploads_shared_outside_scope(
        db,
        (uploaded.id for _, uploaded in sources if uploaded is not None),
        allowed_run_ids,
    )
    for data_source, uploaded in sources:
        read_under = profiled.get(data_source.source_profile_revision_id, _NOT_PROFILED)
        if uploaded is not None and uploaded.id in shared_outside:
            omitted.append(
                {
                    "filename": uploaded.filename,
                    "data_source_id": str(data_source.id),
                    **read_under,
                    "source_type": data_source.source_type,
                    "reason": SHARED_UPLOAD_OUTSIDE_SCOPE,
                }
            )
            logger.warning(
                "Run export omitted a shared source file outside delegated scope",
                extra={
                    "run_id": str(run.id),
                    "data_source_id": str(data_source.id),
                    "reason": SHARED_UPLOAD_OUTSIDE_SCOPE,
                },
            )
            continue
        if report := reports.get(data_source.id):
            identity = {
                "data_source_id": str(data_source.id),
                "filename": uploaded.filename if uploaded is not None else data_source.source_name,
            }
            if report.omissions:
                reported.append({**identity, "omissions": report.omissions})
            if report.clock is not None:
                clocks.append({**identity, **report.clock})
        if not include_files:
            continue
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
                member=f"{member_prefix}{_unique_member(used, uploaded.filename)}",
                filename=uploaded.filename,
                data_source_id=str(data_source.id),
                source_type=data_source.source_type,
                read_under=read_under,
                path=path,
                checksum=data_source.checksum if data_source.checksum != "" else None,
            )
        )
    return SourceSelection(included=included, omitted=omitted, reports=reported, clocks=clocks)


def delegated_allowed_run_ids(actor: Principal) -> frozenset[UUID] | None:
    """Return the fixed-run allow-list for a delegated ``runs`` credential, else ``None``."""
    if actor.delegated is not None and actor.delegated.resource_mode == "runs":
        return actor.delegated.run_ids
    return None


def live_curation_actions(
    db: Session,
    run: Run,
    actions: Iterable[CurationAction],
    allowed_run_ids: frozenset[UUID] | None,
) -> Iterator[CurationAction]:
    """Keep authorized actions while at least one of their source targets is live."""
    removed = {
        str(key)
        for key in db.scalars(
            select(DataSource.id).where(
                DataSource.run_id == run.id, DataSource.removed_at.is_not(None)
            )
        )
    }
    for action in actions:
        if not _curation_action_in_scope(action, allowed_run_ids):
            continue
        targets = action.target_identity
        if isinstance(targets, dict):
            targets = [targets]
        if (
            removed
            and bool(targets)
            and all(
                str(item.get("primary", item).get("data_source_id")) in removed for item in targets
            )
        ):
            continue
        yield action


def _curation_action_in_scope(
    action: CurationAction,
    allowed_run_ids: frozenset[UUID] | None,
) -> bool:
    """Return whether ``action`` touches only runs inside ``allowed_run_ids``."""
    if allowed_run_ids is None:
        return True
    allowed_strs = {str(run_id) for run_id in allowed_run_ids}
    action_run_ids = (action.audit_target_metadata or {}).get("run_ids")
    return (
        isinstance(action_run_ids, list)
        and bool(action_run_ids)
        and all(isinstance(item, str) and item in allowed_strs for item in action_run_ids)
    )


def _uploads_shared_outside_scope(
    db: Session,
    upload_ids: Iterable[UUID],
    allowed_run_ids: frozenset[UUID] | None,
) -> set[UUID]:
    """Return upload IDs also referenced by any data source outside ``allowed_run_ids``."""
    if allowed_run_ids is None:
        return set()
    candidates = set(upload_ids)
    if not candidates:
        return set()
    rows = (
        db.query(DataSource.uploaded_file_id)
        .filter(
            DataSource.uploaded_file_id.in_(candidates),
            or_(DataSource.run_id.is_(None), ~DataSource.run_id.in_(allowed_run_ids)),
        )
        .distinct()
        .all()
    )
    return {upload_id for (upload_id,) in rows if upload_id is not None}


def _data_source_uploads(
    db: Session,
    run: Run,
) -> list[tuple[DataSource, UploadedFile | None]]:
    """Load the run's data sources outer-joined to their upload, so sources without one show."""
    return [
        (source, upload)
        for source, upload in db.query(DataSource, UploadedFile)
        .outerjoin(UploadedFile, DataSource.uploaded_file_id == UploadedFile.id)
        .filter(DataSource.removed_at.is_(None), DataSource.run_id == run.id)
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
    if uploaded.file_path is None or uploaded.file_path == "":
        return None, NO_SOURCE_PATH
    try:
        path = resolve_upload_path(uploaded.file_path)
    except ValueError:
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
