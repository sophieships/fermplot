"""Splitting a staged file into runs, one series each, and reading what became of each."""

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, UploadFile
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api import upload_options
from app.api.command_routes import BodyLimit, no_store_route
from app.api.endpoints import upload as upload_endpoint
from app.api.refusals import coded_refusal, refusal_responses, validation_responses
from app.api.source_file_split_commands import SPLIT_INVALID, SplitPlan, queue_split
from app.api.upload_files import (
    StagedUpload,
    StreamedUpload,
    open_staged_source,
    promote_upload,
    validate_mime_type,
    validate_zip_upload,
)
from app.core.authorization import active_workspace, require_workspace_technician
from app.core.commands import require_idempotency_key
from app.core.layout_profile.admission import admit_name
from app.core.layout_profile.grammar import LayoutProfile, require_splittable, select_series
from app.core.layout_profile.refusal import LAYOUT_PROFILE_INVALID, LayoutRefusal
from app.core.profiled_table import profiled_interpretation
from app.core.rate_limit import DATA_LIMIT, UPLOAD_LIMIT, limiter
from app.core.source_interpretation import SourceInterpretation
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.schemas.auth import Principal
from app.schemas.source_file_split import (
    SPLIT_BODY_BYTES,
    SPLIT_ROWS_MAX,
    SourceFileSplitRead,
    SourceFileSplitReceiptRead,
    SourceFileSplitRequest,
)
from app.services.source_file_preview import PREVIEW_BOUND_EXCEEDED, staged_series
from app.services.source_file_splits import split_outcome
from app.services.staged_source_files import StagedBytes, staged_bytes

ROWS_EXCEEDED = "source_file_split_rows_exceeded"
TOO_LARGE_CODE = "source_file_split_too_large"

router = APIRouter(
    route_class=no_store_route(
        "invalid_source_file_split_request", max_body=BodyLimit(SPLIT_BODY_BYTES, TOO_LARGE_CODE)
    )
)

_TEXT: dict[str, object] = {"type": "string"}
_INTEGER: dict[str, object] = {"type": "integer"}
_CODED: dict[str, object] = {"type": "object", "required": ["code"], "properties": {"code": _TEXT}}
_NOT_FOUND = refusal_responses(404, "Not in the active workspace", coded_refusal("not_found"))
_ROW_ERROR: dict[str, object] = {
    "type": "object",
    "required": ["pointer", "code", "series"],
    "properties": {"pointer": _TEXT, "code": _TEXT, "series": _TEXT},
}


def _interpretations(
    staged: StagedBytes, file: UploadFile, profile: LayoutProfile, timezone: str | None
) -> dict[str, SourceInterpretation]:
    file.file.seek(0)
    labels = staged_series(staged.size, file.file, profile)
    found = {}
    for label, _ in labels:
        try:
            found[label] = profiled_interpretation(select_series(profile, label), timezone)
        except ValidationError as exc:
            raise LayoutRefusal(
                LAYOUT_PROFILE_INVALID,
                "A series label in the file cannot be selected",
                {"series": label[:255]},
            ) from exc
    return found


@router.post(
    "/source-files/{source_file_id}/split",
    response_model=SourceFileSplitReceiptRead,
    status_code=202,
    operation_id="split_source_file",
    responses={
        **_NOT_FOUND,
        **refusal_responses(
            409,
            "The staged file was consumed, the volume cannot hold it, or the key was reused",
            _CODED,
        ),
        **refusal_responses(
            412, "A study's ETag is stale", coded_refusal("precondition_failed", etag=_TEXT)
        ),
        **refusal_responses(
            413,
            "The request body, or the file, is over a bound",
            coded_refusal(TOO_LARGE_CODE),
            coded_refusal(PREVIEW_BOUND_EXCEEDED, limit=_INTEGER, found=_INTEGER),
        ),
        **refusal_responses(
            428, "A row's study has no ETag", coded_refusal("precondition_required")
        ),
        **validation_responses(
            coded_refusal("invalid_source_file_split_request"),
            coded_refusal(LAYOUT_PROFILE_INVALID, message=_TEXT),
            coded_refusal(ROWS_EXCEEDED, limit=_INTEGER, found=_INTEGER),
            coded_refusal(
                SPLIT_INVALID,
                errors={"type": "array", "items": _ROW_ERROR},
                error_total=_INTEGER,
            ),
        ),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(UPLOAD_LIMIT)
def split_source_file(
    request: Request,
    response: Response,
    source_file_id: UUID,
    body: SourceFileSplitRequest,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
):
    """Promote a staged file into one source and ingestion job per row, in one command.

    Each row reads one series of the file, the ``select`` its profile adds, into an
    existing run, a planned unit or a new run. Every row is checked before anything is
    written, and a refusal names each failing row; once queued, each series ingests and
    fails alone. Series the rows leave out are not read.
    """
    if len(body.rows) > SPLIT_ROWS_MAX:
        raise Refusal(
            RefusalKind.INVALID, ROWS_EXCEEDED, limit=SPLIT_ROWS_MAX, found=len(body.rows)
        )
    workspace_id = active_workspace(actor).id
    staged_source = staged_bytes(db, workspace_id, source_file_id)
    profile = upload_options.parse_layout_document(body.layout_profile)
    with open_staged_source(upload_endpoint.UPLOAD_STORAGE_DIR, staged_source) as file:
        try:
            require_splittable(profile)
            workbook = admit_name(staged_source.name, profile)
            if workbook:
                validate_zip_upload(file)
            else:
                validate_mime_type(file, upload_endpoint.LAYOUT_PROFILE_MIME_TYPES)
            interpretations = _interpretations(staged_source, file, profile, body.timezone)
        except LayoutRefusal as exc:
            raise upload_options.coded_refusal(exc) from exc
        plan = SplitPlan(
            rows=body.rows,
            interpretations=interpretations,
            etags=body.experiment_etags,
            timezone=body.timezone,
        )
        file_id = str(staged_source.id)

        def queue(streamed: StreamedUpload):
            staged = StagedUpload(
                file_id=file_id,
                safe_name=Path(staged_source.name).name,
                path=streamed.path,
                checksum=streamed.checksum,
                interpretation=profiled_interpretation(profile, body.timezone),
                file_kind="timeseries",
                source_kind="timeseries",
                storage_root=upload_endpoint.UPLOAD_STORAGE_DIR,
                created_paths=streamed.created_paths,
                staged_file_id=staged_source.id,
            )
            return queue_split(
                request=request,
                response=response,
                db=db,
                actor=actor,
                idempotency_key=idempotency_key,
                plan=plan,
                staged=staged,
                enqueue=upload_endpoint.enqueue_ingestion_job,
            )

        return promote_upload(
            db,
            file=file,
            file_id=file_id,
            workspace_id=workspace_id,
            staged_source=staged_source,
            storage_root=upload_endpoint.UPLOAD_STORAGE_DIR,
            max_bytes=upload_endpoint.MAX_FILE_SIZE,
            queue=queue,
        )


@router.get(
    "/source-file-splits/{split_id}",
    response_model=SourceFileSplitRead,
    operation_id="get_source_file_split",
    responses={
        **_NOT_FOUND,
        **validation_responses(coded_refusal("invalid_source_file_split_request")),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def get_source_file_split(
    request: Request,
    split_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Read each series of a split: its run, its latest job, and failures grouped by code."""
    return split_outcome(db, active_workspace(actor).id, split_id)
