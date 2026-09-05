"""Ingestion pipeline status and reprocessing endpoints."""

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import (
    require_auth,
    workspace_enforcement_enabled,
)
from app.core.authorization import (
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import DataSource, IngestionJob, Measurement, Run, UploadedFile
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
from app.services.source_kinds import refuse_assay_reprocess
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from app.workers.retry_policy import policy_for

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(require_auth)])

TERMINAL_FAILURE_STATUSES = {"failed", "dead_letter"}
ACTIVE_SOURCE_CONSTRAINT = "uq_ingestion_jobs_active_source"


def _public_step_details(job: IngestionJob) -> dict[str, object]:
    """Remove worker payloads, file paths, and internal failure data from progress."""
    public: dict[str, object] = {}
    for step, raw_details in (job.step_details or {}).items():
        if step in {"worker", "result"} or not isinstance(raw_details, dict):
            continue
        public[step] = {
            key: value
            for key, value in raw_details.items()
            if key not in {"file_path", "checksum"}
        }
    return public


def _error_code(job: IngestionJob) -> str | None:
    """Read a stable public error code from a terminal worker failure."""
    detail = job.error_detail if isinstance(job.error_detail, dict) else {}
    code = detail.get("code")
    return str(code) if code else None


def _assay_unit_incompatible_message(detail: dict) -> str:
    """Name the row a dimension refusal came from, so the file can be corrected."""
    row = detail.get("row")
    analyte = detail.get("analyte")
    unit = detail.get("unit")
    canonical = detail.get("canonical_unit")
    if not all(value is not None for value in (row, analyte, unit, canonical)):
        return "A row reports a unit that cannot be converted to its analyte's unit."
    return (
        f"Row {row} reports {analyte} in {unit}, which cannot be converted to "
        f"{canonical}. Correct the unit and upload the file again."
    )


def _safe_error_message(job: IngestionJob) -> str | None:
    """Map internal worker failures to safe user-facing causes."""
    if job.status not in TERMINAL_FAILURE_STATUSES:
        return None
    code = _error_code(job)
    detail = job.error_detail if isinstance(job.error_detail, dict) else {}
    if code == "assay_unit_incompatible":
        return _assay_unit_incompatible_message(detail)
    messages = {
        "source_file_missing": "The retained source file is unavailable.",
        "assay_csv_invalid": "The assay file could not be processed.",
        "no_columns_matched_metric_catalog": (
            "No uploaded columns matched the metric catalog."
        ),
        "no_rows_parsed": "No measurement rows could be read from the file.",
        "unknown_analyte": "A row names an analyte that is not in the metric catalog.",
        "unknown_unit": "A row names a unit symbol the unit catalog does not define.",
    }
    return messages.get(
        code,
        "Ingestion could not be completed. Retry later or contact an administrator.",
    )


def _principal_can_retry(principal: Principal) -> bool:
    """Return whether this principal's active role reaches technician."""
    eligible = {"technician", "scientist", "admin"}
    if principal.active_workspace is not None:
        return principal.active_workspace.role in eligible
    return bool(eligible.intersection(principal.roles))


def _retry_allowed(job: IngestionJob, principal: Principal) -> bool:
    """Return whether a terminal failure can be explicitly retried here."""
    if job.status not in TERMINAL_FAILURE_STATUSES or not _principal_can_retry(principal):
        return False
    return policy_for(_error_code(job)).operator_retry


def _active_ingestion_job(
    db: Session,
    data_source_id: object,
    *,
    exclude_job_id: object = None,
) -> IngestionJob | None:
    """Return the generation currently holding this source's active slot."""
    query = db.query(IngestionJob).filter(
        IngestionJob.data_source_id == data_source_id,
        IngestionJob.status.in_(("pending", "running")),
    )
    if exclude_job_id is not None:
        query = query.filter(IngestionJob.id != exclude_job_id)
    return query.order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc()).first()


def _is_active_source_conflict(exc: IntegrityError) -> bool:
    """Return whether this violation is the one active generation per source.

    Any other integrity error is a defect rather than a race, and reporting it as
    an active sibling would hide it behind a conflict the client can retry.
    """
    diagnostics = getattr(getattr(exc, "orig", None), "diag", None)
    return getattr(diagnostics, "constraint_name", None) == ACTIVE_SOURCE_CONSTRAINT


def _already_active(data_source_id: object, active_job: IngestionJob | None) -> HTTPException:
    """Build the stable conflict naming the generation that holds the slot."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "ingestion_already_active",
            "data_source_id": str(data_source_id),
            "job_id": str(active_job.id) if active_job is not None else None,
            "message": "This data source already has active ingestion work",
        },
    )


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
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List ingestion jobs for a run (via DataSource join)."""
    run = None
    if workspace_enforcement_enabled():
        run = (
            scope_workspace_query(db.query(Run), Run.workspace_id, principal)
            .filter(Run.id == run_id)
            .first()
        )
        if run is None:
            raise workspace_not_found("Run not found")
    data_sources = (
        scope_workspace_query(db.query(DataSource), DataSource.workspace_id, principal)
        .filter(DataSource.run_id == (run.id if run is not None else run_id))
        .all()
    )
    ds_ids = [str(ds.id) for ds in data_sources]

    jobs = (
        db.query(IngestionJob)
        .filter(IngestionJob.data_source_id.in_(ds_ids))
        .order_by(IngestionJob.created_at.desc())
        .all()
    )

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


@router.get(
    "/ingestions",
    response_model=IngestionJobListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_ingestions(
    request: Request,
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
    since: datetime | None = Query(None),
    status: str | None = Query(None),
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
    if status is not None:
        query = query.filter(IngestionJob.status == status)

    total = query.count()
    rows = (
        query.order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    file_ids = [file_id for _, _, _, file_id, _, _ in rows if file_id is not None]
    row_counts = (
        {
            str(file_id): count
            for file_id, count in scope_workspace_query(
                db.query(Measurement.file_id, func.count(Measurement.id)),
                Measurement.workspace_id,
                principal,
            )
            .filter(Measurement.file_id.in_(file_ids))
            .group_by(Measurement.file_id)
            .all()
        }
        if file_ids
        else {}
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
                # Zero when a file ingested no rows; null only when there is no file.
                row_count=None if file_id is None else row_counts.get(str(file_id), 0),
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
    row = (
        (
            db.query(IngestionJob, DataSource, Run, UploadedFile)
            .join(DataSource, IngestionJob.data_source_id == DataSource.id)
            .join(Run, DataSource.run_id == Run.id)
            .outerjoin(UploadedFile, DataSource.uploaded_file_id == UploadedFile.id)
            .filter(IngestionJob.id == job_id)
            .first()
        )
        if not workspace_enforcement_enabled()
        else (
            scope_workspace_query(
                db.query(IngestionJob, DataSource, Run, UploadedFile)
                .join(DataSource, IngestionJob.data_source_id == DataSource.id)
                .join(Run, DataSource.run_id == Run.id)
                .outerjoin(UploadedFile, DataSource.uploaded_file_id == UploadedFile.id),
                DataSource.workspace_id,
                principal,
            )
            .filter(IngestionJob.id == job_id)
            .first()
        )
    )
    if row is None:
        raise workspace_not_found(f"Ingestion job {job_id} not found")
    job, data_source, run, uploaded_file = row
    return _job_detail(job, data_source, run, uploaded_file, principal)


@router.post(
    "/ingestions/{job_id}/retry",
    response_model=IngestionAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def retry_ingestion_job(
    request: Request,
    job_id: str,
    principal: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Retry one authorized terminal generation without replacing its workspace."""
    row = (
        scope_workspace_query(
            db.query(IngestionJob, DataSource)
            .join(DataSource, IngestionJob.data_source_id == DataSource.id),
            DataSource.workspace_id,
            principal,
        )
        .filter(IngestionJob.id == job_id)
        .first()
    )
    if row is None:
        raise workspace_not_found(f"Ingestion job {job_id} not found")
    job, data_source = row
    if not _retry_allowed(job, principal):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "ingestion_not_retryable",
                "job_id": job_id,
                "message": "This ingestion job cannot be retried",
            },
        )
    active_job = _active_ingestion_job(db, job.data_source_id, exclude_job_id=job.id)
    if active_job is not None:
        raise _already_active(job.data_source_id, active_job)
    try:
        retried = IngestionWorker(db).operator_retry(job.id)
    except IntegrityError as exc:
        # A sibling took the source's active slot between the precondition above
        # and this commit, which is the whole reason the precondition is not the
        # guard (#660).
        db.rollback()
        if not _is_active_source_conflict(exc):
            raise
        raise _already_active(
            job.data_source_id,
            _active_ingestion_job(db, job.data_source_id, exclude_job_id=job.id),
        ) from exc
    return IngestionAcceptedResponse(
        id=str(retried.id),
        data_source_id=str(retried.data_source_id),
        run_id=str(data_source.run_id),
        status=retried.status,
        current_step=retried.current_step,
        created_at=retried.created_at,
        completed_at=retried.completed_at,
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
    data_source_id: str,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Trigger reprocessing of a data source through the full pipeline."""
    data_source = (
        db.get(DataSource, data_source_id)
        if not workspace_enforcement_enabled()
        else (
            scope_workspace_query(
                db.query(DataSource),
                DataSource.workspace_id,
                actor,
            )
            .filter(DataSource.id == data_source_id)
            .first()
        )
    )
    if data_source is None:
        raise workspace_not_found(f"DataSource {data_source_id} not found")
    # Before the active-job check: an assay source is refused whatever its queue state (#644).
    refuse_assay_reprocess(data_source)
    workspace_id = getattr(data_source, "workspace_id", LEGACY_QUARANTINE_ID)
    run = db.get(Run, data_source.run_id)
    if run is None:
        raise workspace_not_found("Run not found")

    active_job = _active_ingestion_job(db, data_source.id)
    if active_job is not None:
        raise _already_active(data_source_id, active_job)
    try:
        job = enqueue_reprocess_job(
            db,
            data_source_id=data_source_id,
            actor=actor.display_name or str(actor.id),
            workspace_id=workspace_id,
        )
        db.commit()
        response_payload = IngestionAcceptedResponse(
            id=str(job.id),
            data_source_id=str(job.data_source_id),
            run_id=str(data_source.run_id),
            status=job.status,
            current_step=job.current_step,
            completed_at=job.completed_at,
            created_at=job.created_at,
        )
    except IntegrityError as exc:
        db.rollback()
        if not _is_active_source_conflict(exc):
            raise
        raise _already_active(
            data_source_id,
            _active_ingestion_job(db, data_source.id),
        ) from exc
    except Exception as exc:
        db.rollback()
        logger.error("Reprocessing failed for %s: %s", data_source_id, exc, exc_info=True)
        raise HTTPException(500, f"Reprocessing failed: {exc}") from exc

    return response_payload
