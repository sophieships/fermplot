"""Ingestion pipeline status and reprocessing endpoints."""

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func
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
    IngestionJobDetail,
    IngestionJobListItem,
    IngestionJobListResponse,
    IngestionJobSummary,
    IngestionMutationResponse,
    RunIngestionHistoryResponse,
)
from app.services.audit_context import AuditContext
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.run_data_revisions import bump_run_data_revisions
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(require_auth)])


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

    # One grouped count over the page's files rather than a count per row: the data
    # library lists these jobs and has to say how much data each one actually landed,
    # which is the question "status: completed" does not answer.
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
                # Zero for a file that landed nothing; null only when there is no file to
                # count against.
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
    job = (
        db.get(IngestionJob, job_id)
        if not workspace_enforcement_enabled()
        else (
            scope_workspace_query(
                db.query(IngestionJob).join(
                    DataSource,
                    IngestionJob.data_source_id == DataSource.id,
                ),
                DataSource.workspace_id,
                principal,
            )
            .filter(IngestionJob.id == job_id)
            .first()
        )
    )
    if job is None:
        raise workspace_not_found(f"Ingestion job {job_id} not found")

    return IngestionJobDetail(
        id=str(job.id),
        data_source_id=str(job.data_source_id),
        status=job.status,
        actor=job.actor,
        current_step=job.current_step,
        step_details=job.step_details or {},
        error_message=job.error_message,
        error_detail=job.error_detail,
        job_attempt=getattr(job, "job_attempt", 0) or 0,
        last_error_at=getattr(job, "last_error_at", None),
        last_error_type=getattr(job, "last_error_type", None),
        last_error_message=getattr(job, "last_error_message", None),
        started_at=job.started_at,
        completed_at=job.completed_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


@router.post(
    "/ingestions/{data_source_id}/reprocess",
    response_model=IngestionMutationResponse,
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
    workspace_id = getattr(data_source, "workspace_id", LEGACY_QUARANTINE_ID)
    run = db.get(Run, data_source.run_id)
    if run is None:
        raise workspace_not_found("Run not found")

    ctx = AuditContext.from_request(request, actor)
    try:
        job = enqueue_reprocess_job(
            db,
            data_source_id=data_source_id,
            actor=ctx.actor_name,
            workspace_id=workspace_id,
        )
        db.commit()
        IngestionWorker(db, pipeline_cls=IngestionPipeline).run_job(
            job,
            actor=ctx.actor_name,
            ctx=ctx,
            persist_failure=True,
        )
        data_revision = run.data_revision
        if job.status == "completed":
            (revision,) = bump_run_data_revisions(
                db,
                workspace_id=workspace_id,
                run_ids=[data_source.run_id],
            )
            data_revision = revision.data_revision
        response_payload = IngestionMutationResponse(
            id=str(job.id),
            data_source_id=str(job.data_source_id),
            run_id=str(data_source.run_id),
            data_revision=data_revision,
            status=job.status,
            actor=job.actor,
            current_step=job.current_step,
            step_details=job.step_details or {},
            error_message=job.error_message,
            error_detail=job.error_detail,
            job_attempt=getattr(job, "job_attempt", 0) or 0,
            last_error_at=getattr(job, "last_error_at", None),
            last_error_type=getattr(job, "last_error_type", None),
            last_error_message=getattr(job, "last_error_message", None),
            started_at=job.started_at,
            completed_at=job.completed_at,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail={
                "code": "source_file_unresolved",
                "data_source_id": data_source_id,
                "message": str(exc),
            },
        ) from exc
    except FileNotFoundError as exc:
        db.commit()
        raise HTTPException(
            status_code=404,
            detail={
                "code": "source_file_missing",
                "data_source_id": data_source_id,
                "message": "Retained source file is missing",
                "file_path": str(exc),
            },
        ) from exc
    except Exception as exc:
        db.rollback()
        logger.error("Reprocessing failed for %s: %s", data_source_id, exc, exc_info=True)
        raise HTTPException(500, f"Reprocessing failed: {exc}") from exc

    return response_payload
