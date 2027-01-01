"""Ingestion pipeline status and reprocessing endpoints."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import ColumnElement, Exists, exists, func, or_
from sqlalchemy.orm import Session

from app.api.ingestion_queue import (
    ingestion_command,
    refuse_active_generation,
)
from app.api.upload_sources import refuse_reinterpreted_source
from app.auth import (
    optional_idempotency_key,
    parse_id_or_not_found,
    require_auth,
    require_idempotency_key,
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.attempt_policies import policy_for
from app.core.ingestion_status import (
    INGESTION_FAILED,
    IngestionJobOrigin,
    IngestionJobStatus,
    WorkerJobKind,
)
from app.core.listing import Offset, escape_like
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.roles import role_at_least
from app.models.domain import (
    AuditAction,
    CommandReceipt,
    DataSource,
    DataSourceKind,
    IngestionJob,
    Run,
    TargetType,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.ingestion import (
    IngestionAcceptedResponse,
    IngestionJobDetail,
    IngestionJobListItem,
    IngestionJobListResponse,
    IngestionJobSummary,
    IngestionResult,
    ReprocessPayload,
    RunIngestionHistoryResponse,
)
from app.services.audit import log_event
from app.services.command_receipts import CommandContext, CommandRequest, CommandResult
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.metric_mapping_commands import apply_layout_choice
from app.services.run_commands import locked_run
from app.workers.failure_envelope import PRIVATE_CONTEXT_KEYS
from app.workers.ingestion import (
    enqueue_audited_reprocess_job,
    operator_retry,
    processed_row_count,
    single_attempt_job,
)

router = APIRouter(dependencies=[Depends(require_auth)])


def _public_step_details(job: IngestionJob) -> dict[str, object]:
    """Remove worker payloads, file paths, and internal failure data from progress."""
    public: dict[str, object] = {}
    for step, raw_details in (job.step_details or {}).items():
        if step in {"worker", "result"} or not isinstance(raw_details, dict):
            continue
        public[step] = {
            key: value
            for key, value in raw_details.items()
            if key not in PRIVATE_CONTEXT_KEYS
            and key not in {"omissions", "omitted_channels", "omitted_metrics", "sample_codes"}
        }
    return public


def _error_code(job: IngestionJob) -> str | None:
    """Read a stable public error code from a terminal worker failure."""
    detail = job.error_detail if isinstance(job.error_detail, dict) else {}
    code = detail.get("code")
    return str(code) if code else None


def _safe_error_message(job: IngestionJob) -> str | None:
    """Map one terminal worker failure to its safe user-facing cause."""
    if not INGESTION_FAILED.holds(job.status):
        return None
    detail = job.error_detail if isinstance(job.error_detail, dict) else {}
    return safe_failure_message(_error_code(job), detail)


def _principal_can_retry(principal: Principal) -> bool:
    """Return whether this principal's active role reaches technician."""
    if principal.active_workspace is not None:
        return role_at_least(principal.active_workspace.role, "technician")
    return any(role_at_least(role, "technician") for role in principal.roles)


def _retry_allowed(job: IngestionJob, principal: Principal) -> bool:
    """Return whether a terminal failure can be explicitly retried here."""
    if not INGESTION_FAILED.holds(job.status) or not _principal_can_retry(principal):
        return False
    return policy_for(_error_code(job)).operator_retry and not single_attempt_job(job)


def _job_detail(
    job: IngestionJob,
    data_source: DataSource,
    run: Run,
    uploaded_file: UploadedFile | None,
    principal: Principal,
) -> IngestionJobDetail:
    """Build the workspace-scoped public lifecycle response for one job."""
    raw_result = (job.step_details or {}).get("result")
    result = IngestionResult.model_validate(raw_result) if isinstance(raw_result, dict) else None
    return IngestionJobDetail(
        id=str(job.id),
        data_source_id=str(job.data_source_id),
        run_id=str(run.id),
        filename=uploaded_file.filename if uploaded_file is not None else None,
        status=job.live_status,
        actor=job.actor,
        current_step=job.current_step,
        step_details=_public_step_details(job),
        failure_kind=getattr(job, "failure_kind", None),
        error_code=_error_code(job),
        safe_error_message=_safe_error_message(job),
        removed=data_source.removed_at is not None,
        retry_allowed=data_source.removed_at is None and _retry_allowed(job, principal),
        result=result,
        curation_action_id=(job.step_details or {}).get("worker", {}).get("curation_action_id"),
        job_attempt=getattr(job, "job_attempt", 0) or 0,
        last_error_at=getattr(job, "last_error_at", None),
        started_at=job.started_at,
        completed_at=job.completed_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


@router.get(
    "/runs/{run_id}/ingestions",
    response_model=RunIngestionHistoryResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_ingestions(
    request: Request,
    run_id: str,
    status: list[IngestionJobStatus] | None = Query(None),
    kind: WorkerJobKind | None = Query(None),
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> RunIngestionHistoryResponse:
    """List a run's ingestion jobs newest first, optionally only of some statuses and one kind."""
    run_uuid = parse_id_or_not_found(run_id)
    run = (
        scope_workspace_query(db.query(Run), Run.workspace_id, principal)
        .filter(Run.id == run_uuid)
        .first()
    )
    if run is None:
        raise workspace_not_found()
    data_sources = (
        scope_workspace_query(db.query(DataSource), DataSource.workspace_id, principal)
        .filter(DataSource.run_id == run_uuid)
        .all()
    )
    ds_ids = [str(ds.id) for ds in data_sources]

    query = db.query(IngestionJob).filter(IngestionJob.data_source_id.in_(ds_ids))
    if status is not None:
        query = query.filter(IngestionJob.live_status.in_(status))
    if kind is not None:
        query = query.filter(IngestionJob.step_details["worker"]["kind"].astext == kind)
    jobs = query.order_by(IngestionJob.created_at.desc()).all()

    return RunIngestionHistoryResponse(
        run_id=run_id,
        jobs=[
            IngestionJobSummary(
                id=str(j.id),
                data_source_id=str(j.data_source_id),
                status=j.live_status,
                current_step=j.current_step,
                created_at=j.created_at,
                completed_at=j.completed_at,
            )
            for j in jobs
        ],
    )


def _job_counts(job: IngestionJob) -> dict[str, int | None]:
    """Read generation statistics without borrowing a newer canonical file's rows."""
    details = job.step_details or {}
    fields = {
        "row_count": ("curate", "rows_curated"),
        "samples_created": ("assay_ingest", "samples_created"),
        "assay_results_created": ("assay_ingest", "assay_results_created"),
    }
    counts = {
        field: details.get(step, {}).get(counter) for field, (step, counter) in fields.items()
    }
    counts["rows_processed"] = processed_row_count(details)
    return counts


CURATION_JOB_KINDS = ("remap_metric", "reverse_remap")
JOB_RECEIPT_KINDS = ("ingestion_job", "duplicate_ingestion_job")


def _curation_job() -> ColumnElement[bool]:
    worker = IngestionJob.step_details["worker"]
    # The worker records the action only once it runs, so a queued curation job is known by kind.
    return or_(
        func.coalesce(worker["kind"].astext, "").in_(CURATION_JOB_KINDS),
        worker["curation_action_id"].astext.is_not(None),
    )


def _started_by(principal: Principal) -> Exists:
    return exists().where(
        CommandReceipt.workspace_id == DataSource.workspace_id,
        CommandReceipt.principal_id == principal.id,
        CommandReceipt.result_kind.in_(JOB_RECEIPT_KINDS),
        CommandReceipt.result_id == IngestionJob.id,
    )


@router.get(
    "/ingestions",
    response_model=IngestionJobListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_ingestions(
    request: Request,
    limit: int = Query(20, ge=1, le=200),
    offset: Offset = 0,
    since: datetime | None = Query(None),
    status: list[IngestionJobStatus] | None = Query(None),
    origin: IngestionJobOrigin | None = Query(None),
    started_by_me: bool = Query(False),
    search: Annotated[
        str | None,
        Query(
            min_length=1, max_length=255, description="Case-insensitive literal filename substring."
        ),
    ] = None,
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> IngestionJobListResponse:
    """List the workspace's ingestion jobs by creation time, newest first (via DataSource join)."""
    query = scope_workspace_query(
        db.query(
            IngestionJob,
            DataSource.run_id,
            Run.name,
            UploadedFile.id,
            UploadedFile.filename,
            UploadedFile.file_size,
        )
        .join(DataSource, IngestionJob.data_source_id == DataSource.id)
        .join(Run, DataSource.run_id == Run.id)
        .outerjoin(UploadedFile, DataSource.uploaded_file_id == UploadedFile.id),
        DataSource.workspace_id,
        principal,
    )
    if since is not None:
        query = query.filter(IngestionJob.created_at >= since)
    if status is not None:
        query = query.filter(IngestionJob.live_status.in_(status))
    if origin is not None:
        curation = _curation_job()
        query = query.filter(curation if origin == IngestionJobOrigin.CURATION else ~curation)
    if started_by_me:
        query = query.filter(_started_by(principal))
    if search is not None:
        query = query.filter(UploadedFile.filename.ilike(f"%{escape_like(search)}%", escape="\\"))

    total = query.count()
    rows = (
        query.order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    return IngestionJobListResponse(
        jobs=[
            IngestionJobListItem(
                id=str(job.id),
                data_source_id=str(job.data_source_id),
                status=job.live_status,
                current_step=job.current_step,
                created_at=job.created_at,
                completed_at=job.completed_at,
                run_id=str(run_id),
                run_name=run_name,
                filename=filename,
                file_size_bytes=file_size,
                **_job_counts(job),
            )
            for job, run_id, run_name, file_id, filename, file_size in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(rows) < total,
    )


@router.get(
    "/ingestions/{job_id}",
    response_model=IngestionJobDetail,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_ingestion_job(
    request: Request,
    job_id: str,
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> IngestionJobDetail:
    """Get detailed status of a single ingestion job."""
    job_uuid = parse_id_or_not_found(job_id)
    row = (
        scope_workspace_query(
            db.query(IngestionJob, DataSource, Run, UploadedFile)
            .join(DataSource, IngestionJob.data_source_id == DataSource.id)
            .join(Run, DataSource.run_id == Run.id)
            .outerjoin(UploadedFile, DataSource.uploaded_file_id == UploadedFile.id),
            DataSource.workspace_id,
            principal,
        )
        .filter(IngestionJob.id == job_uuid)
        .first()
    )
    if row is None:
        raise workspace_not_found()
    job, data_source, run, uploaded_file = row
    return _job_detail(job, data_source, run, uploaded_file, principal)


def _visible_job(
    db: Session, principal: Principal, job_id: UUID, *, lock: bool = False
) -> tuple[IngestionJob, DataSource]:
    """Return the job and its source inside the principal's workspace."""
    query = scope_workspace_query(
        db.query(IngestionJob, DataSource).join(
            DataSource, IngestionJob.data_source_id == DataSource.id
        ),
        DataSource.workspace_id,
        principal,
    ).filter(IngestionJob.id == job_id)
    if lock:
        # FOR NO KEY UPDATE lets a running attempt retain its foreign-key locks on the job.
        query = query.with_for_update(of=IngestionJob, key_share=True).populate_existing()
    row = query.first()
    if row is None:
        raise workspace_not_found()
    job, source = row
    return job, source


def _visible_source(db: Session, principal: Principal, source_id: UUID) -> DataSource:
    """Return the source the principal's workspace can see, or raise not-found."""
    data_source = (
        scope_workspace_query(db.query(DataSource), DataSource.workspace_id, principal)
        .filter(DataSource.id == source_id)
        .first()
    )
    if data_source is None or data_source.source_kind == DataSourceKind.EVENTS:
        raise workspace_not_found()
    return data_source


def _stage_retry(db: Session, context: CommandContext, job_id: UUID) -> CommandResult:
    """Reset one terminal generation under its row lock, so a second actor sees a claim."""
    _, source = _visible_job(db, context.actor, job_id)
    run = locked_run(db, context, source.run_id)
    job, source = _visible_job(db, context.actor, job_id, lock=True)
    if not _retry_allowed(job, context.actor):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "ingestion_not_retryable",
                "job_id": str(job_id),
                "message": "This ingestion job cannot be retried",
            },
        )
    refuse_active_generation(db, job.data_source_id, exclude_job_id=job.id)
    refuse_reinterpreted_source(db, run.id, source.checksum, source.interpretation_fingerprint)
    before = {
        "status": job.status,
        "current_step": job.current_step,
        "job_attempt": job.job_attempt,
    }
    operator_retry(db, job.id, context)
    db.flush()
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.INGESTION_JOB,
        target_id=str(job.id),
        before=before,
        after={"status": job.status, "current_step": job.current_step, "job_attempt": 0},
        workspace_id=context.workspace_id,
        strict=True,
    )
    return CommandResult(202, "ingestion_job", job.id, None, None)


def _stage_reprocess(
    db: Session, context: CommandContext, source_id: UUID, mapping_id: UUID | None = None
) -> CommandResult:
    """Queue a new reprocess generation for a source with no active one."""
    data_source = _visible_source(db, context.actor, source_id)
    run = locked_run(db, context, data_source.run_id)
    refuse_active_generation(db, data_source.id)
    refuse_reinterpreted_source(
        db, run.id, data_source.checksum, data_source.interpretation_fingerprint
    )
    if mapping_id is not None:
        for other in apply_layout_choice(db, context, source_id, mapping_id):
            _stage_reprocess(db, context, other)
    job = enqueue_audited_reprocess_job(db, context, data_source)
    return CommandResult(202, "ingestion_job", job.id, None, None)


@router.post(
    "/ingestions/{job_id}/retry",
    response_model=IngestionAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def retry_ingestion_job(
    request: Request,
    response: Response,
    job_id: str,
    key: str | None = Depends(optional_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> IngestionAcceptedResponse:
    """Retry one authorized terminal generation without replacing its workspace."""
    job_uuid = parse_id_or_not_found(job_id)
    return ingestion_command(
        request,
        response,
        db,
        actor,
        CommandRequest("ingestion.retry", key, path={"job_id": str(job_uuid)}, body={}),
        handler=lambda context: _stage_retry(db, context, job_uuid),
        check_visibility=lambda: _visible_job(db, actor, job_uuid),
        source_of=lambda: _visible_job(db, actor, job_uuid)[1].id,
        exclude_job_id=job_uuid,
    )


@router.post(
    "/ingestions/{data_source_id}/reprocess",
    response_model=IngestionAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def reprocess_data_source(
    request: Request,
    response: Response,
    data_source_id: str,
    payload: ReprocessPayload,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> IngestionAcceptedResponse:
    """Trigger reprocessing of a data source through the full pipeline."""
    source_uuid = parse_id_or_not_found(data_source_id)
    return ingestion_command(
        request,
        response,
        db,
        actor,
        CommandRequest(
            "ingestion.reprocess",
            key,
            path={"data_source_id": str(source_uuid)},
            body=payload.model_dump(mode="json"),
        ),
        handler=lambda context: _stage_reprocess(
            db, context, source_uuid, payload.apply_mapping_to_layout
        ),
        check_visibility=lambda: _visible_source(db, actor, source_uuid),
        source_of=lambda: source_uuid,
    )
