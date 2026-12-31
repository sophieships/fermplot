"""The run, data source and audit rows an upload writes, and the lookups that guard them."""

import logging
import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import parse_id_or_not_found, workspace_not_found
from app.core.clock import utc_now
from app.core.source_interpretation import SourceInterpretation
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, DataSource, IngestionJob, Run, TargetType, UploadedFile
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext
from app.services.command_transactions import is_command_busy_error
from app.services.run_drafts import create_draft
from app.services.staged_source_files import active_source, live_successors

logger = logging.getLogger(__name__)


def find_duplicate_datasource(
    db: Session,
    run: Run,
    checksum: str,
    interpretation_fingerprint: str,
    *,
    earlier: DataSource | None = None,
) -> DataSource | None:
    """Return a source with identical bytes and interpretation in the target run."""
    query = (
        db.query(DataSource)
        .join(Run, DataSource.run_id == Run.id)
        .filter(DataSource.workspace_id == Run.workspace_id)
    )
    direct = query.filter(
        DataSource.run_id == run.id,
        DataSource.removed_at.is_(None),
        DataSource.checksum == checksum,
        DataSource.interpretation_fingerprint == interpretation_fingerprint,
    ).first()
    if direct is not None:
        return direct
    successors = live_successors({checksum}, workspace_id=run.workspace_id, run_id=run.id)
    match = query.join(successors, DataSource.id == successors.c.source_id).add_columns(Run.name)
    if earlier is not None:
        match = match.filter(DataSource.id != earlier.id)
    if current := match.first():
        source, name = current
        raise Refusal(
            RefusalKind.CONFLICT,
            "newer_source_exists",
            message=f"This file is now {source.source_name} in {name}. Open that run to review it.",
            run_id=str(source.run_id),
            data_source_id=str(source.id),
        )
    return None


def refuse_reinterpreted_source(
    db: Session,
    run_id: uuid.UUID,
    checksum: str | None,
    interpretation_fingerprint: str,
) -> None:
    """Refuse a conflicting active interpretation on the run the caller has locked.

    A source is active unless every ingestion job it has ended failed or dead-lettered;
    a source written without jobs, as the corpus loader writes, is active.
    """
    if checksum is None:
        return
    reinterpreted = (
        db.query(DataSource)
        .filter(
            DataSource.run_id == run_id,
            DataSource.removed_at.is_(None),
            DataSource.checksum == checksum,
            DataSource.interpretation_fingerprint != interpretation_fingerprint,
            active_source(),
        )
        .order_by(DataSource.created_at, DataSource.id)
        .first()
    )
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
    run_name: str,
    drop_created: bool = False,
    source_id: uuid.UUID | None = None,
) -> tuple[Run, DataSource]:
    """Create a new run and attached data source for an uploaded file.

    The source takes the uploaded file's id unless the caller names another, as a split
    does for each of its series.
    """
    db_run = create_draft(
        db,
        workspace_id=workspace_id,
        name=run_name,
        timezone=interpretation.timezone,
        run_metadata={"source_file": safe_name, **({"drop_created": True} if drop_created else {})},
    )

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
    refuse_reinterpreted_source(db, run.id, checksum, interpretation.fingerprint)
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


def queue_ingestion(
    enqueue: Callable[..., IngestionJob],
    db: Session,
    context: CommandContext,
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
            context,
            file_path=str(stored_path),
            data_source_id=str(source.id),
            run_id=str(source.run_id),
            timezone_name=timezone,
            actor=actor_name,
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
