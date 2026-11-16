"""The run, data source and audit rows an upload writes, and the lookups that guard them."""

import logging
import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import exists, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.authorization import parse_id_or_not_found, workspace_not_found
from app.core.ingestion_status import INGESTION_ACTIVE, INGESTION_FAILED
from app.core.run_status import RunStatus
from app.core.source_interpretation import SourceInterpretation
from app.models.domain import AuditAction, DataSource, IngestionJob, Run, TargetType, UploadedFile
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.command_receipts import is_command_busy_error

logger = logging.getLogger(__name__)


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


def find_reinterpreted_source(
    db: Session,
    run_id: uuid.UUID,
    checksum: str,
    interpretation_fingerprint: str,
) -> DataSource | None:
    """Return an active source holding the same bytes under another interpretation.

    A source is active unless every ingestion job it has ended failed or dead-lettered;
    a source written without jobs, as the corpus loader writes, is active.
    """
    has_job = exists().where(IngestionJob.data_source_id == DataSource.id)
    has_live_job = exists().where(
        IngestionJob.data_source_id == DataSource.id,
        ~INGESTION_FAILED.sql(IngestionJob.status),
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
    source_id: uuid.UUID,
    run_id: uuid.UUID,
    safe_name: str,
    uploaded_file: UploadedFile,
    checksum: str,
    workspace_id: uuid.UUID,
    source_kind: str,
    interpretation: SourceInterpretation,
    source_profile_revision_id: uuid.UUID | None,
) -> DataSource:
    return DataSource(
        id=source_id,
        workspace_id=workspace_id,
        run_id=run_id,
        uploaded_file_id=uploaded_file.id,
        source_type="csv_upload",
        source_kind=source_kind,
        interpretation_timezone=interpretation.timezone,
        timestamp_policy=interpretation.timestamp_policy,
        parser_version=interpretation.parser_version,
        interpretation_options=interpretation.options,
        source_profile_revision_id=source_profile_revision_id,
        channel_rules_revision_id=source_profile_revision_id,
        source_name=safe_name,
        checksum=checksum,
        ingested_at=utc_now(),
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
    source_profile_revision_id: uuid.UUID | None,
    source_id: uuid.UUID | None = None,
    run_name: str | None = None,
) -> tuple[Run, DataSource]:
    """Create a new run and attached data source for an uploaded file.

    The source takes the uploaded file's id and the run the file's stem unless the
    caller names them, as a split does for each of its series.
    """
    db_run = Run(
        workspace_id=workspace_id,
        name=Path(safe_name).stem if run_name is None else run_name,
        status=RunStatus.DRAFT,
        timezone=interpretation.timezone,
        run_metadata={"source_file": safe_name},
    )
    db.add(db_run)
    db.flush()

    db_data_source = _new_source(
        source_id=uploaded_file.id if source_id is None else source_id,
        run_id=db_run.id,
        safe_name=safe_name,
        uploaded_file=uploaded_file,
        checksum=checksum,
        workspace_id=workspace_id,
        source_kind=source_kind,
        interpretation=interpretation,
        source_profile_revision_id=source_profile_revision_id,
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
    source_profile_revision_id: uuid.UUID | None,
    source_id: uuid.UUID | None = None,
) -> DataSource:
    """Create a new data source attached to an existing run the caller has locked."""
    reinterpreted = find_reinterpreted_source(db, run.id, checksum, interpretation.fingerprint)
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
        source_id=uploaded_file.id if source_id is None else source_id,
        run_id=run.id,
        safe_name=safe_name,
        uploaded_file=uploaded_file,
        checksum=checksum,
        workspace_id=workspace_id,
        source_kind=source_kind,
        interpretation=interpretation,
        source_profile_revision_id=source_profile_revision_id,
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
            INGESTION_ACTIVE.sql(IngestionJob.status),
        )
        .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
        .first()
    )


def queue_ingestion(
    enqueue: Callable[..., IngestionJob],
    db: Session,
    *,
    stored_path: Path,
    source: DataSource,
    actor_name: str,
    timezone: str | None,
    destination_intent_id: uuid.UUID | None = None,
) -> IngestionJob:
    """Queue a new source's ingestion job, refusing with a correlation id when it cannot be.

    Raises:
        HTTPException: ``500 ingestion_queue_creation_failed`` when the job is not queued.
    """
    try:
        return enqueue(
            db,
            file_path=str(stored_path),
            data_source_id=str(source.id),
            run_id=str(source.run_id),
            timezone_name=timezone,
            actor=actor_name,
            workspace_id=source.workspace_id,
            destination_intent_id=destination_intent_id,
        )
    except Exception as exc:
        if is_command_busy_error(exc):
            raise
        correlation_id = str(uuid.uuid4())
        logger.exception(
            "Ingestion queue creation failed for data source %s (correlation_id=%s)",
            source.id,
            correlation_id,
        )
        raise HTTPException(
            500,
            detail={
                "code": "ingestion_queue_creation_failed",
                "message": "The ingestion job could not be queued.",
                "correlation_id": correlation_id,
            },
        ) from exc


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
        log_event(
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
            strict=True,
        )
    log_event(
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
        strict=True,
    )
