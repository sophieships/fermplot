"""The run, data source and audit rows an upload writes, and the lookups that guard them."""

import uuid
from datetime import datetime, timezone as tz
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import exists, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.authorization import parse_id_or_not_found, workspace_not_found
from app.core.run_status import RunStatus
from app.core.source_interpretation import SourceInterpretation
from app.models.domain import AuditAction, DataSource, IngestionJob, Run, TargetType, UploadedFile
from app.services.audit import log_event, warn_if_audit_not_staged
from app.services.audit_context import AuditContext


def find_duplicate_datasource(
    db: Session,
    run_id: str,
    checksum: str,
    interpretation_fingerprint: str,
) -> DataSource | None:
    """Return a source with identical bytes and interpretation in the target run."""
    query = db.query(DataSource).join(Run, DataSource.run_id == Run.id).filter(
        DataSource.workspace_id == Run.workspace_id
    )
    return query.filter(
        DataSource.run_id == run_id,
        DataSource.checksum == checksum,
        DataSource.interpretation_fingerprint == interpretation_fingerprint,
    ).first()


def _find_reinterpreted_source(
    db: Session,
    run_id: uuid.UUID,
    checksum: str,
    interpretation_fingerprint: str,
) -> DataSource | None:
    """Return an active source holding the same bytes under another interpretation.

    A source is active unless every ingestion job it has ended failed or dead-lettered;
    a source written without jobs, as the corpus loader and screening publication do,
    is active.
    """
    has_job = exists().where(IngestionJob.data_source_id == DataSource.id)
    has_live_job = exists().where(
        IngestionJob.data_source_id == DataSource.id,
        IngestionJob.status.notin_(("failed", "dead_letter")),
    )
    return (
        db.query(DataSource)
        .filter(
            DataSource.run_id == run_id,
            DataSource.checksum == checksum,
            DataSource.interpretation_fingerprint != interpretation_fingerprint,
            or_(~has_job, has_live_job),
        )
        .order_by(DataSource.created_at, DataSource.id)
        .first()
    )


def get_run_or_404(db: Session, run_id: str) -> Run:
    """Fetch a run by ID or raise 404."""
    run_uuid = parse_id_or_not_found(run_id)

    run = db.query(Run).filter(Run.id == run_uuid).first()
    if run is None:
        raise workspace_not_found()
    return run


def _new_source(
    *,
    run_id: uuid.UUID,
    safe_name: str,
    uploaded_file: UploadedFile,
    checksum: str,
    workspace_id: uuid.UUID,
    source_kind: str,
    interpretation: SourceInterpretation,
) -> DataSource:
    return DataSource(
        id=uploaded_file.id,
        workspace_id=workspace_id,
        run_id=run_id,
        uploaded_file_id=uploaded_file.id,
        source_type="csv_upload",
        source_kind=source_kind,
        interpretation_timezone=interpretation.timezone,
        timestamp_policy=interpretation.timestamp_policy,
        parser_version=interpretation.parser_version,
        interpretation_options=interpretation.options,
        source_name=safe_name,
        checksum=checksum,
        ingested_at=datetime.now(tz.utc),
    )


def create_run_and_datasource(
    db: Session,
    *,
    safe_name: str,
    interpretation: SourceInterpretation,
    uploaded_file: UploadedFile,
    checksum: str,
    workspace_id: uuid.UUID,
    source_kind: str,
) -> tuple[Run, DataSource]:
    """Create a new run and attached data source for an uploaded file."""
    db_run = Run(
        workspace_id=workspace_id,
        name=Path(safe_name).stem,
        status=RunStatus.DRAFT,
        timezone=interpretation.timezone,
        run_metadata={"source_file": safe_name},
    )
    db.add(db_run)
    db.flush()

    db_data_source = _new_source(
        run_id=db_run.id,
        safe_name=safe_name,
        uploaded_file=uploaded_file,
        checksum=checksum,
        workspace_id=workspace_id,
        source_kind=source_kind,
        interpretation=interpretation,
    )
    db.add(db_data_source)
    db.flush()
    return db_run, db_data_source


def attach_to_existing_run(
    db: Session,
    *,
    run: Run,
    safe_name: str,
    uploaded_file: UploadedFile,
    checksum: str,
    workspace_id: uuid.UUID,
    source_kind: str,
    interpretation: SourceInterpretation,
) -> DataSource:
    """Create a new data source attached to an existing run."""
    db.query(Run).filter(Run.id == run.id).with_for_update().first()
    reinterpreted = _find_reinterpreted_source(db, run.id, checksum, interpretation.fingerprint)
    if reinterpreted is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "source_interpretation_conflict",
                "message": (
                    f"Source {reinterpreted.id} in this run holds the same file under a "
                    "different interpretation. Upload this file to a new run instead."
                ),
                "data_source_id": str(reinterpreted.id),
            },
        )
    db_data_source = _new_source(
        run_id=run.id,
        safe_name=safe_name,
        uploaded_file=uploaded_file,
        checksum=checksum,
        workspace_id=workspace_id,
        source_kind=source_kind,
        interpretation=interpretation,
    )
    db.add(db_data_source)
    db.flush()
    return db_data_source


def is_duplicate_checksum_integrity_error(exc: IntegrityError) -> bool:
    """Return whether an error came from interpretation-aware duplicate identity."""
    constraint_name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    if constraint_name is not None:
        return constraint_name == "ix_data_sources_run_checksum_interpretation"
    return "ix_data_sources_run_checksum_interpretation" in str(exc)


def active_ingestion_job(db: Session, data_source_id: uuid.UUID) -> IngestionJob | None:
    """Return the durable active generation for one source, if it has one."""
    return (
        db.query(IngestionJob)
        .filter(
            IngestionJob.data_source_id == data_source_id,
            IngestionJob.status.in_(("pending", "running")),
        )
        .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
        .first()
    )


def stage_upload_audits(
    db: Session,
    *,
    ctx: AuditContext,
    workspace_id: uuid.UUID,
    run: Run,
    new_run: bool,
    uploaded_file: UploadedFile,
    data_source: DataSource,
    job: IngestionJob,
    checksum: str,
) -> None:
    """Stage the plain upload's run and upload audit rows."""
    if new_run:
        run_audit_written = log_event(
            db,
            ctx=ctx,
            action=AuditAction.CREATE,
            target_type=TargetType.RUN,
            target_id=str(run.id),
            after={
                "name": run.name,
                "status": run.status,
                "timezone": run.timezone,
                "source_file": uploaded_file.filename,
            },
            workspace_id=workspace_id,
        )
        warn_if_audit_not_staged(
            run_audit_written,
            action=AuditAction.CREATE,
            target_type=TargetType.RUN,
            target_id=str(run.id),
            operation="upload",
            details={
                "filename": uploaded_file.filename,
                "upload_id": str(uploaded_file.id),
                "data_source_id": str(data_source.id),
            },
        )

    upload_audit_written = log_event(
        db,
        ctx=ctx,
        action=AuditAction.CREATE,
        target_type=TargetType.UPLOAD,
        target_id=str(uploaded_file.id),
        after={
            "filename": uploaded_file.filename,
            "data_source_id": str(data_source.id),
            "run_id": str(run.id),
            "checksum": checksum,
            "job_id": str(job.id),
        },
        workspace_id=workspace_id,
    )
    warn_if_audit_not_staged(
        upload_audit_written,
        action=AuditAction.CREATE,
        target_type=TargetType.UPLOAD,
        target_id=str(uploaded_file.id),
        operation="upload",
        details={
            "filename": uploaded_file.filename,
            "run_id": str(run.id),
            "data_source_id": str(data_source.id),
        },
    )
