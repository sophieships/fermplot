"""Splitting a staged file into runs, one series each, and reading what became of each."""

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import upload_options
from app.api.command_routes import BodyLimit, no_store_route
from app.api.endpoints import upload as upload_endpoint
from app.api.endpoints.source_file_preview import PREVIEW_UNAVAILABLE
from app.api.refusals import INTEGER, TEXT, coded_refusal, refusal_responses, validation_responses
from app.api.source_file_split_commands import (
    SPLIT_DUPLICATE,
    SPLIT_INVALID,
    SplitPlan,
    queue_split,
)
from app.api.upload_files import (
    StagedUpload,
    StreamedUpload,
    open_staged_source,
    promote_upload,
    validate_mime_type,
    validate_zip_upload,
)
from app.auth import active_workspace, require_idempotency_key, require_workspace_technician
from app.core.layout_profile import (
    LAYOUT_PROFILE_INVALID,
    LayoutProfile,
    LayoutRefusal,
    admit_name,
    require_splittable,
    select_series,
)
from app.core.profiled_table import profiled_interpretation
from app.core.rate_limit import DATA_LIMIT, UPLOAD_LIMIT, limiter
from app.core.source_interpretation import SourceInterpretation
from app.db.database import get_db
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import StagedSourceFile
from app.schemas.auth import Principal
from app.schemas.source_file_split import (
    SPLIT_BODY_BYTES,
    SPLIT_ROWS_MAX,
    SourceFileSplitRead,
    SourceFileSplitReceiptRead,
    SourceFileSplitRequest,
)
from app.schemas.source_files import IngestedSourceRead, SourceFileSeriesRead
from app.services import upload_storage
from app.services.source_file_preview import PREVIEW_BOUND_EXCEEDED
from app.services.source_file_splits import split_outcome
from app.services.source_preview_jobs import verified_result
from app.services.source_profile_tables import revision_layout
from app.services.source_profiles import approved_revision, workspace_revision
from app.services.staged_source_files import (
    LAYOUT_NOT_MATCHED,
    StagedBytes,
    matching_revision,
    staged_bytes,
    visible_staged_file,
)

ROWS_EXCEEDED = "source_file_split_rows_exceeded"
TOO_LARGE_CODE = "source_file_split_too_large"
INVALID_REQUEST = "invalid_source_file_split_request"

router = APIRouter(
    route_class=no_store_route(
        INVALID_REQUEST, max_body=BodyLimit(SPLIT_BODY_BYTES, TOO_LARGE_CODE)
    )
)

_NOT_FOUND = refusal_responses(404, "Not in the active workspace", coded_refusal("not_found"))
_ROW_ERROR: dict[str, object] = {
    "type": "object",
    "required": ["pointer", "code", "series"],
    "properties": {"pointer": TEXT, "code": TEXT, "series": TEXT},
}


def _split_layout(
    db: Session, workspace_id: UUID, staged_id: UUID, body: SourceFileSplitRequest
) -> tuple[LayoutProfile, UUID | None]:
    """Return the layout a split reads, and the approved revision it is read under, if any.

    A revision is approved on one series of its example, so its selection is dropped and
    each row selects its own. A revision named for a staged file already consumed is
    neither compared nor checked: its command replays the receipt or refuses the file as
    consumed before it reads the revision.

    Raises:
        Refusal: ``422 invalid_source_file_split_request`` when the request names no
            layout, ``422 upload_layout_conflict`` when it names both, ``422
            layout_not_matched`` when the staged file held no table the revision reads, or
            the ``409`` of a revision that is not approved, whose profile is retired or
            whose rules are stale.
        Refusal: ``422 layout_profile_invalid`` for an inline profile not grammar 1.
        NotVisible: No revision in the active workspace has this id.
    """
    revision_id = body.source_profile_revision_id
    if revision_id is None:
        if body.layout_profile is None:
            raise Refusal(
                RefusalKind.INVALID,
                INVALID_REQUEST,
                message="Provide a layout_profile or source_profile_revision_id.",
            )
        return upload_options.parse_layout_document(body.layout_profile), None
    if body.layout_profile is not None:
        raise Refusal(RefusalKind.INVALID, upload_options.LAYOUT_CONFLICT)
    staged = db.scalar(
        select(StagedSourceFile).where(
            StagedSourceFile.id == staged_id, StagedSourceFile.workspace_id == workspace_id
        )
    )
    if staged is None:
        revision = workspace_revision(db, workspace_id, revision_id)
    else:
        revision = approved_revision(db, workspace_id, revision_id)
        if not matching_revision(db, revision, [staged.id]):
            raise Refusal(RefusalKind.INVALID, LAYOUT_NOT_MATCHED)
    return revision_layout(revision).model_copy(update={"series": None}), revision_id


def _interpretations(
    db: Session,
    actor: Principal,
    staged: StagedBytes,
    profile: LayoutProfile,
    body: SourceFileSplitRequest,
) -> dict[str, SourceInterpretation]:
    if staged.reservation_id is None:
        return {}
    row = visible_staged_file(db, active_workspace(actor).id, staged.id)
    selected = sorted({item.series for item in body.rows})
    request = {
        "series": profile.model_dump(mode="json"),
        "read": selected,
        "timezone": body.timezone,
    }
    result = verified_result(db, actor, row, request)
    assert result.result is not None
    labels = SourceFileSeriesRead.model_validate_json(result.result).series
    found = {}
    for item in labels:
        label = item.label
        try:
            found[label] = profiled_interpretation(select_series(profile, label), body.timezone)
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
        **PREVIEW_UNAVAILABLE,
        **_NOT_FOUND,
        **refusal_responses(
            409,
            "The staged file matches a source, was consumed, cannot be held on the volume, "
            "cannot be read under the revision now, or the key was reused",
            coded_refusal(SPLIT_DUPLICATE, ingested_source=IngestedSourceRead.model_json_schema()),
        ),
        **refusal_responses(
            412, "A study's ETag is stale", coded_refusal("precondition_failed", etag=TEXT)
        ),
        **refusal_responses(
            413,
            "The request body, or the file, is over a bound",
            coded_refusal(TOO_LARGE_CODE),
            coded_refusal(PREVIEW_BOUND_EXCEEDED, limit=INTEGER, found=INTEGER),
        ),
        **refusal_responses(
            428, "A row's study has no ETag", coded_refusal("precondition_required")
        ),
        **validation_responses(
            coded_refusal(upload_options.LAYOUT_CONFLICT),
            coded_refusal(LAYOUT_NOT_MATCHED),
            *upload_options.LAYOUT_DOCUMENT_REFUSALS,
            coded_refusal(LAYOUT_PROFILE_INVALID, message=TEXT, series=TEXT),
            upload_options.CONTAINER_MISMATCH,
            coded_refusal(ROWS_EXCEEDED, limit=INTEGER, found=INTEGER),
            coded_refusal(
                SPLIT_INVALID,
                errors={"type": "array", "items": _ROW_ERROR},
                error_total=INTEGER,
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
) -> SourceFileSplitReceiptRead:
    """Promote a staged file into one source and ingestion job per row, in one command.

    The file is read under an inline profile or an approved revision the file matches
    exactly; each source read under a revision records it. Each row reads one series of
    the file, the ``select`` its profile adds, into an existing run, a planned unit or a
    new run. Every row is checked before anything is written, and a refusal names each
    failing row; once queued, each series ingests and fails alone. Series the rows leave
    out are not read.
    """
    if len(body.rows) > SPLIT_ROWS_MAX:
        raise Refusal(
            RefusalKind.INVALID, ROWS_EXCEEDED, limit=SPLIT_ROWS_MAX, found=len(body.rows)
        )
    workspace_id = active_workspace(actor).id
    staged_source = staged_bytes(db, workspace_id, source_file_id)
    profile, revision_id = _split_layout(db, workspace_id, staged_source.id, body)
    with open_staged_source(upload_storage.resolve_upload_storage_dir(), staged_source) as file:
        try:
            require_splittable(profile)
            workbook = admit_name(staged_source.name, profile)
            if workbook:
                validate_zip_upload(file)
            else:
                validate_mime_type(file, upload_endpoint.LAYOUT_PROFILE_MIME_TYPES)
            interpretations = _interpretations(db, actor, staged_source, profile, body)
        except NotVisible:
            # A concurrent promotion may have removed the job during the worker read.
            if staged_bytes(db, workspace_id, source_file_id).reservation_id is not None:
                raise
            interpretations = {}
        except LayoutRefusal as exc:
            raise upload_options.coded_refusal(exc) from exc
        plan = SplitPlan(
            rows=body.rows,
            interpretations=interpretations,
            etags=body.experiment_etags,
            timezone=body.timezone,
        )
        file_id = str(staged_source.id)

        def queue(streamed: StreamedUpload) -> tuple[SourceFileSplitReceiptRead, Path | None]:
            staged = StagedUpload(
                file_id=file_id,
                safe_name=Path(staged_source.name).name,
                path=streamed.path,
                checksum=streamed.checksum,
                interpretation=profiled_interpretation(profile, body.timezone),
                file_kind="timeseries",
                source_kind="timeseries",
                storage_root=upload_storage.resolve_upload_storage_dir(),
                created_paths=streamed.created_paths,
                staged_file_id=staged_source.id,
                source_profile_revision_id=revision_id,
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
            storage_root=upload_storage.resolve_upload_storage_dir(),
            max_bytes=upload_storage.MAX_FILE_SIZE,
            queue=queue,
        )


@router.get(
    "/source-file-splits/{split_id}",
    response_model=SourceFileSplitRead,
    operation_id="get_source_file_split",
    responses={
        **_NOT_FOUND,
        **validation_responses(coded_refusal(INVALID_REQUEST)),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def get_source_file_split(
    request: Request,
    split_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> SourceFileSplitRead:
    """Read each series of a split: its run, its latest job, and failures grouped by code."""
    return split_outcome(db, active_workspace(actor).id, split_id)
