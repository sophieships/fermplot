"""Ingestion pipeline status and reprocessing endpoints."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import exists, func, or_
from sqlalchemy.orm import Session

from app.api.ingestion_queue import (
    refuse_active_generation,
    run_queue_command,
)
from app.core.attempt_policies import policy_for
from app.core.auth import require_auth
from app.core.authorization import (
    parse_id_or_not_found,
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.commands import apply_receipt_headers, require_idempotency_key
from app.core.ingestion_status import INGESTION_FAILED, IngestionJobOrigin, IngestionJobStatus
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    AuditAction,
    CommandReceipt,
    DataSource,
    IngestionJob,
    Run,
    TargetType,
    UploadedFile,
)
from app.kernel.roles import role_at_least
from app.schemas.auth import Principal
from app.schemas.ingestion import (
    IngestionAcceptedResponse,
    IngestionJobDetail,
    IngestionJobListItem,
    IngestionJobListResponse,
    IngestionJobSummary,
    IngestionResult,
    RunIngestionHistoryResponse,
)
from app.services.audit import log_event
from app.services.command_receipts import CommandContext, CommandRequest, CommandResult
from app.services.ingestion_failure_messages import safe_failure_message
from app.workers.failure_envelope import PRIVATE_CONTEXT_KEYS
from app.workers.ingestion import (
    IngestionWorker,
    WorkerJobKind,
    enqueue_reprocess_job,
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
        status=job.status,
        actor=job.actor,
        current_step=job.current_step,
        step_details=_public_step_details(job),
        failure_kind=getattr(job, "failure_kind", None),
        error_code=_error_code(job),
        safe_error_message=_safe_error_message(job),
        retry_allowed=_retry_allowed(job, principal),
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
):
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
    if status:
        query = query.filter(IngestionJob.status.in_(status))
    if kind is not None:
        query = query.filter(IngestionJob.step_details["worker"]["kind"].astext == kind)
    jobs = query.order_by(IngestionJob.created_at.desc()).all()

    return RunIngestionHistoryResponse(
        run_id=run_id,
        jobs=[
            IngestionJobSummary(
                id=str(j.id),
                data_source_id=str(j.data_source_id),
                status=j.status,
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
        field: details.get(step, {}).get(counter)
        for field, (step, counter) in fields.items()
    }
    counts["rows_processed"] = processed_row_count(details)
    return counts


CURATION_JOB_KINDS = ("remap_metric", "reverse_remap")
JOB_RECEIPT_KINDS = ("ingestion_job", "duplicate_ingestion_job")


def _curation_job():
    worker = IngestionJob.step_details["worker"]
    # The worker records the action only once it runs, so a queued curation job is known by kind.
    return or_(
        func.coalesce(worker["kind"].astext, "").in_(CURATION_JOB_KINDS),
        worker["curation_action_id"].astext.is_not(None),
    )


def _started_by(principal: Principal):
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
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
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
    if status:
        query = query.filter(IngestionJob.status.in_(status))
    if origin is not None:
        curation = _curation_job()
        query = query.filter(curation if origin == IngestionJobOrigin.CURATION else ~curation)
    if started_by_me:
        query = query.filter(_started_by(principal))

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
                status=job.status,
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
):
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
) -> IngestionJob:
    """Return the job the principal's workspace can see, or raise not-found."""
    query = scope_workspace_query(
        db.query(IngestionJob).join(DataSource, IngestionJob.data_source_id == DataSource.id),
        DataSource.workspace_id,
        principal,
    ).filter(IngestionJob.id == job_id)
    if lock:
        # Not the joined source: that lock would serialize uploads and requeues on it.
        query = query.with_for_update(of=IngestionJob).populate_existing()
    job = query.first()
    if job is None:
        raise workspace_not_found()
    return job


def _visible_source(db: Session, principal: Principal, source_id: UUID) -> DataSource:
    """Return the source the principal's workspace can see, or raise not-found."""
    data_source = (
        scope_workspace_query(db.query(DataSource), DataSource.workspace_id, principal)
        .filter(DataSource.id == source_id)
        .first()
    )
    if data_source is None:
        raise workspace_not_found()
    return data_source


def _stage_retry(db: Session, context: CommandContext, job_id: UUID) -> CommandResult:
    """Reset one terminal generation under its row lock, so a second actor sees a claim."""
    job = _visible_job(db, context.actor, job_id, lock=True)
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
    before = {
        "status": job.status,
        "current_step": job.current_step,
        "job_attempt": job.job_attempt,
    }
    IngestionWorker(db).operator_retry(job.id)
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


def _stage_reprocess(db: Session, context: CommandContext, source_id: UUID) -> CommandResult:
    """Queue a new reprocess generation for a source with no active one."""
    data_source = _visible_source(db, context.actor, source_id)
    refuse_active_generation(db, data_source.id)
    job = enqueue_reprocess_job(
        db,
        data_source_id=str(data_source.id),
        actor=context.actor.display_name or str(context.actor.id),
        workspace_id=data_source.workspace_id,
    )
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.INGESTION_JOB,
        target_id=str(job.id),
        after={"data_source_id": str(data_source.id), "kind": "reprocess", "status": job.status},
        workspace_id=context.workspace_id,
        strict=True,
    )
    return CommandResult(202, "ingestion_job", job.id, None, None)


def _accepted(db: Session, principal: Principal, job_id: UUID) -> IngestionAcceptedResponse:
    """Answer the job a retry or reprocess receipt names, as it now stands."""
    row = (
        scope_workspace_query(
            db.query(IngestionJob, DataSource.run_id).join(
                DataSource, IngestionJob.data_source_id == DataSource.id
            ),
            DataSource.workspace_id,
            principal,
        )
        .filter(IngestionJob.id == job_id)
        .first()
    )
    if row is None:
        raise workspace_not_found()
    job, run_id = row
    return IngestionAcceptedResponse(
        id=str(job.id),
        data_source_id=str(job.data_source_id),
        run_id=str(run_id),
        status=job.status,
        current_step=job.current_step,
        created_at=job.created_at,
        completed_at=job.completed_at,
    )


def _ingestion_command(
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    *,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], None],
    source_of: Callable[[], UUID],
    exclude_job_id: UUID | None = None,
) -> IngestionAcceptedResponse:
    """Run one technician queue write and answer its job as it now stands."""
    outcome = run_queue_command(
        request,
        db,
        actor,
        command,
        handler=handler,
        check_visibility=check_visibility,
        source_of=source_of,
        minimum_role="technician",
        exclude_job_id=exclude_job_id,
    )
    apply_receipt_headers(response, outcome.receipt, replayed=outcome.replayed)
    return _accepted(db, actor, outcome.receipt.result_id)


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
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Retry one authorized terminal generation without replacing its workspace."""
    job_uuid = parse_id_or_not_found(job_id)
    return _ingestion_command(
        request,
        response,
        db,
        actor,
        CommandRequest("ingestion.retry", key, path={"job_id": str(job_uuid)}, body={}),
        handler=lambda context: _stage_retry(db, context, job_uuid),
        check_visibility=lambda: _visible_job(db, actor, job_uuid),
        source_of=lambda: _visible_job(db, actor, job_uuid).data_source_id,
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
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Trigger reprocessing of a data source through the full pipeline."""
    source_uuid = parse_id_or_not_found(data_source_id)
    return _ingestion_command(
        request,
        response,
        db,
        actor,
        CommandRequest(
            "ingestion.reprocess", key, path={"data_source_id": str(source_uuid)}, body={}
        ),
        handler=lambda context: _stage_reprocess(db, context, source_uuid),
        check_visibility=lambda: _visible_source(db, actor, source_uuid),
        source_of=lambda: source_uuid,
    )
