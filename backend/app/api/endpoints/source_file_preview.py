"""Inspecting a staged source file, and previewing it under a layout profile, with no write."""

from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api import upload_options
from app.api.command_routes import BodyLimit, no_store_route
from app.api.endpoints import upload as upload_endpoint
from app.api.refusals import coded_refusal, refusal_responses, validation_responses
from app.core.authorization import active_workspace, require_workspace_technician
from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile.admission import admit_name
from app.core.layout_profile.refusal import LAYOUT_PROFILE_INVALID, LayoutRefusal
from app.core.rate_limit import QUERY_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import NotVisible
from app.models.domain import StagedSourceFile
from app.schemas.auth import Principal
from app.schemas.source_files import (
    PREVIEW_BODY_BYTES,
    SourceFileInspection,
    SourceFilePreview,
    SourceFilePreviewRequest,
)
from app.services.source_file_preview import inspect_staged_file, preview_staged_file
from app.services.staged_source_files import visible_staged_file

TOO_LARGE_CODE = "source_file_preview_too_large"

router = APIRouter(route_class=no_store_route(
    "invalid_source_file_request", max_body=BodyLimit(PREVIEW_BODY_BYTES, TOO_LARGE_CODE)
))

_TEXT: dict[str, object] = {"type": "string"}
_NOT_FOUND = refusal_responses(
    404, "No staged source file in the active workspace has this id", coded_refusal("not_found")
)
_INVALID = coded_refusal("invalid_source_file_request")


def _staged(db: Session, actor: Principal, source_file_id: UUID) -> tuple[StagedSourceFile, Path]:
    row = visible_staged_file(db, active_workspace(actor).id, source_file_id)
    return row, upload_endpoint.UPLOAD_STORAGE_DIR / row.file_path


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError as exc:
        raise NotVisible() from exc


def _document(layout_profile: dict[str, Any]) -> str:
    try:
        return canonical_bytes(layout_profile, UTF8_COMPACT).decode()
    except UnicodeEncodeError as exc:
        raise upload_options.coded_refusal(
            LayoutRefusal(
                LAYOUT_PROFILE_INVALID,
                "layout_profile holds a lone surrogate, which UTF-8 cannot encode",
                {},
            )
        ) from exc


@router.get(
    "/source-files/{source_file_id}/inspection",
    response_model=SourceFileInspection,
    operation_id="inspect_source_file",
    responses={**_NOT_FOUND, **validation_responses(_INVALID)},
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(QUERY_LIMIT)
def inspect_source_file(
    request: Request,
    source_file_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Read a staged delimited file's table, its draft layout profile and metric suggestions."""
    row, path = _staged(db, actor, source_file_id)
    return inspect_staged_file(db, row, _read(path))


@router.post(
    "/source-files/{source_file_id}/preview",
    response_model=SourceFilePreview,
    operation_id="preview_source_file",
    responses={
        **_NOT_FOUND,
        **refusal_responses(
            413, "The request body is over its bound", coded_refusal(TOO_LARGE_CODE)
        ),
        **validation_responses(
            _INVALID,
            coded_refusal(LAYOUT_PROFILE_INVALID, message=_TEXT),
            coded_refusal("layout_container_mismatch", message=_TEXT, container=_TEXT),
        ),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(QUERY_LIMIT)
def preview_source_file(
    request: Request,
    source_file_id: UUID,
    body: SourceFilePreviewRequest,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Read a staged file in full under a layout profile, writing nothing.

    The response shows each series as ingestion would bind it, or the refusal ingestion
    would record, and the digest of what it shows. A refused file is still a 200.
    """
    row, path = _staged(db, actor, source_file_id)
    profile = upload_options.parse_layout_profile(_document(body.layout_profile))
    try:
        if profile.target != "timeseries":
            raise LayoutRefusal(
                LAYOUT_PROFILE_INVALID,
                f"A {profile.target} layout_profile is not previewed",
                {"target": profile.target},
            )
        admit_name(row.original_name, profile)
    except LayoutRefusal as exc:
        raise upload_options.coded_refusal(exc) from exc
    try:
        return preview_staged_file(db, row, path, profile, body.timezone)
    except FileNotFoundError as exc:
        raise NotVisible() from exc
