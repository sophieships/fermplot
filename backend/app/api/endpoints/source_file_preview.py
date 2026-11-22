"""Inspecting a staged source file, and previewing it under a layout profile, with no write."""

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api import upload_options
from app.api.command_routes import BodyLimit, no_store_route
from app.api.endpoints import upload as upload_endpoint
from app.api.refusals import coded_refusal, refusal_responses, validation_responses
from app.core.authorization import active_workspace, require_workspace_technician
from app.core.layout_profile.admission import admit_name
from app.core.layout_profile.grammar import MAX_SHEET_NAME_CHARS, require_splittable
from app.core.layout_profile.refusal import (
    LAYOUT_CONTAINER_MISMATCH,
    LAYOUT_HEADER_ROW_OUT_OF_RANGE,
    LAYOUT_PROFILE_INVALID,
    LAYOUT_SHEET_NOT_FOUND,
    LayoutRefusal,
)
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
    SourceFileSeriesRead,
    SourceFileSeriesRequest,
)
from app.services.channel_rules import RULE_INVALID, pin_rules
from app.services.source_file_inspection import inspect_staged_file
from app.services.source_file_preview import (
    PREVIEW_BOUND_EXCEEDED,
    admit_preview,
    preview_staged_file,
    series_listing,
)
from app.services.staged_source_files import visible_staged_file

TOO_LARGE_CODE = "source_file_preview_too_large"

router = APIRouter(route_class=no_store_route(
    "invalid_source_file_request", max_body=BodyLimit(PREVIEW_BODY_BYTES, TOO_LARGE_CODE)
))

_TEXT: dict[str, object] = {"type": "string"}
_ROW: dict[str, object] = {"type": "integer"}
_NOT_FOUND = refusal_responses(
    404, "No staged source file in the active workspace has this id", coded_refusal("not_found")
)
_INVALID = coded_refusal("invalid_source_file_request")
PAST_BOUND = coded_refusal(
    PREVIEW_BOUND_EXCEEDED,
    message=_TEXT,
    bound={"type": "string", "enum": ["bytes", "records"]},
    limit={"type": "integer"},
    found={"type": "integer"},
)
RULE_REFUSED = coded_refusal(
    RULE_INVALID, channel=_TEXT, field={"type": "string", "enum": ["metric_id", "unit_id"]}
)


def _staged(db: Session, actor: Principal, source_file_id: UUID) -> tuple[StagedSourceFile, Path]:
    row = visible_staged_file(db, active_workspace(actor).id, source_file_id)
    return row, upload_endpoint.UPLOAD_STORAGE_DIR / row.file_path


@router.get(
    "/source-files/{source_file_id}/inspection",
    response_model=SourceFileInspection,
    operation_id="inspect_source_file",
    responses={
        **_NOT_FOUND,
        **refusal_responses(413, "The file is over the preview's byte bound", PAST_BOUND),
        **validation_responses(
            _INVALID,
            coded_refusal(LAYOUT_SHEET_NOT_FOUND, message=_TEXT, sheet=_TEXT),
            coded_refusal(
                LAYOUT_HEADER_ROW_OUT_OF_RANGE, message=_TEXT, header_row=_ROW, rows=_ROW
            ),
            coded_refusal(
                LAYOUT_CONTAINER_MISMATCH,
                message=_TEXT,
                extensions={"type": "array", "items": _TEXT},
            ),
        ),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(QUERY_LIMIT)
def inspect_source_file(
    request: Request,
    source_file_id: UUID,
    sheet: str | None = Query(None, min_length=1, max_length=MAX_SHEET_NAME_CHARS),
    header_row: int | None = Query(None, ge=1),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Read a staged file's table, its draft layout profile, its matches and metric suggestions.

    A workbook lists its sheets, their tables and the sheets that share a layout.
    ``sheet`` and the one-based ``header_row`` draft from the table a person chose; one
    the file does not have is a 422. ``matches`` lists each live profile whose latest
    approved revision reads the file exactly, or in part with the body that proposes its
    next revision. Nothing is chosen: an upload names the revision, and when two match
    exactly a person picks one.
    """
    row, path = _staged(db, actor, source_file_id)
    try:
        return inspect_staged_file(db, row, path, sheet, header_row)
    except FileNotFoundError as exc:
        raise NotVisible() from exc
    except LayoutRefusal as exc:
        raise upload_options.coded_refusal(exc) from exc


@router.post(
    "/source-files/{source_file_id}/preview",
    response_model=SourceFilePreview,
    operation_id="preview_source_file",
    responses={
        **_NOT_FOUND,
        **refusal_responses(
            413,
            "The request body, or the file, is over a preview bound",
            coded_refusal(TOO_LARGE_CODE),
            PAST_BOUND,
        ),
        **validation_responses(
            _INVALID,
            *upload_options.LAYOUT_DOCUMENT_REFUSALS,
            coded_refusal(LAYOUT_PROFILE_INVALID, message=_TEXT, target=_TEXT),
            upload_options.CONTAINER_MISMATCH,
            RULE_REFUSED,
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
    """Read a staged file in full under a layout profile and channel rules, writing nothing.

    The response shows each series as ingestion would bind it, by its rule or by the
    resolver, or the refusal ingestion would record, and the digest of what it shows. A
    metric rule sent without its fingerprints is pinned to the catalogue as it stands. A
    file ingestion would refuse is still a 200; a file over a preview bound is a 413, and
    can still be promoted.
    """
    row, path = _staged(db, actor, source_file_id)
    profile = upload_options.parse_layout_document(body.layout_profile)
    try:
        admit_preview(row, profile)
    except LayoutRefusal as exc:
        raise upload_options.coded_refusal(exc) from exc
    rules = pin_rules(db, body.channels)
    try:
        return preview_staged_file(db, row, path, profile, body.timezone, rules)
    except FileNotFoundError as exc:
        raise NotVisible() from exc


@router.post(
    "/source-files/{source_file_id}/series",
    response_model=SourceFileSeriesRead,
    operation_id="list_source_file_series",
    responses={
        **_NOT_FOUND,
        **refusal_responses(
            413,
            "The request body, or the file, is over a preview bound",
            coded_refusal(TOO_LARGE_CODE),
            PAST_BOUND,
        ),
        **validation_responses(
            _INVALID, *upload_options.LAYOUT_DOCUMENT_REFUSALS, upload_options.CONTAINER_MISMATCH
        ),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(QUERY_LIMIT)
def list_source_file_series(
    request: Request,
    source_file_id: UUID,
    body: SourceFileSeriesRequest,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """List the series a staged file holds under a profile that selects none, writing nothing.

    Each series key value, or each series label, comes in file order with the data rows
    it holds. A row the file's ingestion would refuse, such as one with no series key, is a
    200 with that refusal and no series.
    """
    row, path = _staged(db, actor, source_file_id)
    profile = upload_options.parse_layout_document(body.layout_profile)
    try:
        require_splittable(profile)
        admit_name(row.original_name, profile)
    except LayoutRefusal as exc:
        raise upload_options.coded_refusal(exc) from exc
    try:
        return series_listing(row, path, profile)
    except FileNotFoundError as exc:
        raise NotVisible() from exc
