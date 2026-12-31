"""Inspecting a staged source file, and previewing it under a layout profile, in the worker."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api import upload_options
from app.api.command_routes import BodyLimit, no_store_route
from app.api.refusals import INTEGER, TEXT, coded_refusal, refusal_responses, validation_responses
from app.auth import active_workspace, require_workspace_technician
from app.core.layout_profile import (
    LAYOUT_HEADER_ROW_OUT_OF_RANGE,
    LAYOUT_SHEET_NOT_FOUND,
    MAX_SHEET_NAME_CHARS,
    LayoutRefusal,
    admit_name,
    require_splittable,
)
from app.core.rate_limit import DATA_LIMIT, STAGE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import NotVisible
from app.models.domain import SourcePreviewJob, StagedSourceFile
from app.schemas.auth import Principal
from app.schemas.source_files import (
    PREVIEW_BODY_BYTES,
    SourceFileInspection,
    SourceFilePreview,
    SourceFilePreviewRequest,
    SourceFileSeriesRead,
    SourceFileSeriesRequest,
    SourcePreviewPending,
    SpecifiedSchemaRequest,
    SpecifiedSchemaReview,
)
from app.services import source_preview_jobs as jobs
from app.services.channel_rules import RULE_INVALID, pin_rules
from app.services.command_transactions import execute_bounded_command
from app.services.source_file_inspection import inspect_staged_file
from app.services.source_file_preview import PREVIEW_BOUND_EXCEEDED, admit_preview
from app.services.staged_source_files import visible_staged_file
from app.services.upload_storage import resolve_upload_path

TOO_LARGE_CODE = "source_file_preview_too_large"

router = APIRouter(
    route_class=no_store_route(
        "invalid_source_file_request", max_body=BodyLimit(PREVIEW_BODY_BYTES, TOO_LARGE_CODE)
    )
)

_NOT_FOUND = refusal_responses(
    404, "No staged source file in the active workspace has this id", coded_refusal("not_found")
)
_INVALID = coded_refusal("invalid_source_file_request")
PAST_BOUND = coded_refusal(
    PREVIEW_BOUND_EXCEEDED,
    message=TEXT,
    bound={"type": "string", "enum": ["bytes", "records"]},
    limit=INTEGER,
    found=INTEGER,
)
RULE_REFUSED = coded_refusal(
    RULE_INVALID, channel=TEXT, field={"type": "string", "enum": ["metric_id", "unit_id"]}
)


PREVIEW_UNAVAILABLE = refusal_responses(
    503,
    "Review still running or failed",
    coded_refusal("source_preview_pending"),
    coded_refusal("source_preview_failed"),
    coded_refusal("scientific_read_unavailable"),
)


_JOB_RESPONSES = {
    **_NOT_FOUND,
    202: {"model": SourcePreviewPending, "description": "Read the job again for the result"},
    **refusal_responses(409, "Review cancelled", coded_refusal("source_preview_cancelled")),
    **refusal_responses(
        503,
        "Review failed",
        coded_refusal("source_preview_failed"),
        coded_refusal("scientific_read_unavailable"),
    ),
}


def _response(read: SourcePreviewPending | SourcePreviewJob) -> Response:
    if isinstance(read, SourcePreviewPending):
        return Response(read.model_dump_json(), status_code=202, media_type="application/json")
    return Response(read.result, media_type="application/json")


def _submit(
    request: Request, db: Session, actor: Principal, row: StagedSourceFile, body: dict[str, Any]
) -> Response:
    wait = 0.0 if request.headers.get("Prefer") == "respond-async" else 2.0
    return _response(jobs.submit(db, actor, row, body, wait=wait))


@router.get(
    "/source-files/{source_file_id}/jobs/{job_id}",
    response_model=SourceFileInspection
    | SourceFilePreview
    | SpecifiedSchemaReview
    | SourceFileSeriesRead,
    operation_id="read_source_preview_job",
    responses={
        **_JOB_RESPONSES,
        **validation_responses(_INVALID),
        **refusal_responses(413, "Over the upload limit", PAST_BOUND),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def read_source_preview_job(
    request: Request,
    source_file_id: UUID,
    job_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> Response:
    return _response(jobs.outcome(db, active_workspace(actor).id, source_file_id, job_id))


@router.delete(
    "/source-files/{source_file_id}/jobs/{job_id}",
    status_code=204,
    operation_id="cancel_source_preview_job",
    responses={**_NOT_FOUND, **validation_responses(_INVALID)},
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(STAGE_LIMIT)
def cancel_source_preview_job(
    request: Request,
    source_file_id: UUID,
    job_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> Response:
    execute_bounded_command(db, lambda _: jobs.cancel(db, actor, source_file_id, job_id))
    return Response(status_code=204)


@router.get(
    "/source-files/{source_file_id}/inspection",
    response_model=SourceFileInspection,
    operation_id="inspect_source_file",
    responses={
        **_JOB_RESPONSES,
        **refusal_responses(413, "The file is over the preview's byte bound", PAST_BOUND),
        **validation_responses(
            _INVALID,
            coded_refusal(LAYOUT_SHEET_NOT_FOUND, message=TEXT, sheet=TEXT),
            coded_refusal(
                LAYOUT_HEADER_ROW_OUT_OF_RANGE, message=TEXT, header_row=INTEGER, rows=INTEGER
            ),
        ),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(STAGE_LIMIT)
def inspect_source_file(
    request: Request,
    source_file_id: UUID,
    sheet: str | None = Query(None, min_length=1, max_length=MAX_SHEET_NAME_CHARS),
    header_row: int | None = Query(None, ge=1),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> SourceFileInspection | Response:
    """Read a staged file's table, its draft layout profile, its matches and metric suggestions.

    A workbook lists its sheets, their tables and the sheets that share a layout.
    ``sheet`` and the one-based ``header_row`` draft from the table a person chose; one
    the file does not have is a 422. ``matches`` lists each live profile whose latest
    approved revision reads the file exactly, or in part with the body that proposes its
    next revision. Nothing is chosen: an upload names the revision, and when two match
    exactly a person picks one.
    """
    row = visible_staged_file(db, active_workspace(actor).id, source_file_id)
    if (
        request.headers.get("Prefer") == "return=representation"
        and row.size_bytes <= 512 * 1024
        and row.original_name.lower().endswith(".csv")
    ):
        path = resolve_upload_path(row.file_path)
        try:
            return inspect_staged_file(db, row, path, sheet, header_row)
        except FileNotFoundError as exc:
            raise NotVisible() from exc
        except LayoutRefusal as exc:
            raise upload_options.coded_refusal(exc) from exc
    return _submit(request, db, actor, row, {"sheet": sheet, "header_row": header_row})


@router.post(
    "/source-files/{source_file_id}/preview",
    response_model=SourceFilePreview,
    operation_id="preview_source_file",
    responses={
        **_JOB_RESPONSES,
        **refusal_responses(
            413,
            "The request body, or the file, is over a preview bound",
            coded_refusal(TOO_LARGE_CODE),
            PAST_BOUND,
        ),
        **validation_responses(
            _INVALID,
            *upload_options.LAYOUT_DOCUMENT_REFUSALS,
            upload_options.CONTAINER_MISMATCH,
            RULE_REFUSED,
        ),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(STAGE_LIMIT)
def preview_source_file(
    request: Request,
    source_file_id: UUID,
    body: SourceFilePreviewRequest,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> Response:
    """Return a worker preview and digest or a pending job for a longer read."""
    row = visible_staged_file(db, active_workspace(actor).id, source_file_id)
    profile = upload_options.parse_layout_document(body.layout_profile)
    try:
        admit_preview(row, profile)
    except LayoutRefusal as exc:
        raise upload_options.coded_refusal(exc) from exc
    rules = pin_rules(db, body.channels)
    review = jobs.preview_request(profile, body.timezone, rules, body.omission_offset)
    return _submit(request, db, actor, row, review)


@router.post(
    "/source-files/{source_file_id}/series",
    response_model=SourceFileSeriesRead,
    operation_id="list_source_file_series",
    responses={
        **_JOB_RESPONSES,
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
@limiter.limit(STAGE_LIMIT)
def list_source_file_series(
    request: Request,
    source_file_id: UUID,
    body: SourceFileSeriesRequest,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> Response:
    """List the series a staged file holds under a profile that selects none, writing nothing.

    Each series key value, series label or read block comes in file order with the data
    rows it holds. A row the file's ingestion would refuse, such as one with no series key, is a
    200 with that refusal and no series.
    """
    row = visible_staged_file(db, active_workspace(actor).id, source_file_id)
    profile = upload_options.parse_layout_document(body.layout_profile)
    try:
        require_splittable(profile)
        admit_name(row.original_name, profile)
    except LayoutRefusal as exc:
        raise upload_options.coded_refusal(exc) from exc
    return _submit(request, db, actor, row, {"series": profile.model_dump(mode="json")})


@router.post(
    "/source-files/{source_file_id}/specified-schema",
    response_model=SpecifiedSchemaReview,
    operation_id="review_specified_schema",
    responses={
        **_JOB_RESPONSES,
        **refusal_responses(
            413, "A review bound was exceeded", coded_refusal(TOO_LARGE_CODE), PAST_BOUND
        ),
        **validation_responses(_INVALID, RULE_REFUSED),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(STAGE_LIMIT)
def review_specified_schema(
    request: Request,
    source_file_id: UUID,
    body: SpecifiedSchemaRequest,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> Response:
    """Check named columns, then preview only a completely matched file."""
    row = visible_staged_file(db, active_workspace(actor).id, source_file_id)
    return _submit(request, db, actor, row, body.model_dump(mode="json"))
