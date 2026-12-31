"""Read and update ingestion artifacts."""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.ingestion_status import IngestionJobStatus, UploadedFileStatus
from app.core.run_status import RunStatus
from app.models.domain import (
    AuditAction,
    DataSource,
    IngestionJob,
    Run,
    TargetType,
    UploadedFile,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.run_status_moves import publish_run_status

RUN_INGESTION_INCOMPLETE_KEY = "ingestion_incomplete"

logger = logging.getLogger(__name__)


def omitted_readings(job: IngestionJob | None) -> int:
    if job is None or job.status != IngestionJobStatus.COMPLETED:
        return 0
    return (job.step_details or {}).get("result", {}).get("omitted_readings", 0)


def excel_time_rows(job: IngestionJob | None) -> tuple[int, int] | None:
    """Return the close Excel dates from this job's published result."""
    if job is None or job.status != IngestionJobStatus.COMPLETED:
        return None
    result = (job.step_details or {}).get("result") or {}
    rows = result.get("excel_time_rows")
    return None if rows is None else (rows[0], rows[1])


def _run_metadata(run: Run) -> dict[str, object]:
    return dict(run.run_metadata) if isinstance(run.run_metadata, dict) else {}


def _source_upload(
    db: Session,
    job: IngestionJob,
) -> tuple[DataSource | None, UploadedFile | None]:
    data_source = db.get(DataSource, job.data_source_id)
    uploaded_file = (
        db.get(UploadedFile, data_source.uploaded_file_id)
        if data_source is not None and data_source.uploaded_file_id is not None
        else None
    )
    return data_source, uploaded_file


def _clear_upload_failure(uploaded_file: UploadedFile, target: UploadedFileStatus) -> None:
    uploaded_file.status = target
    upload_metadata = (
        dict(uploaded_file.upload_metadata)
        if isinstance(uploaded_file.upload_metadata, dict)
        else {}
    )
    upload_metadata.pop("ingestion_error", None)
    upload_metadata.pop("ingestion_error_code", None)
    uploaded_file.upload_metadata = upload_metadata


def reopen_failed_upload(db: Session, job: IngestionJob) -> None:
    """Return a failed upload to processing when an operator retries its job."""
    _data_source, uploaded_file = _source_upload(db, job)
    if uploaded_file is not None and uploaded_file.status == UploadedFileStatus.FAILED:
        _clear_upload_failure(uploaded_file, UploadedFileStatus.PROCESSING)


def demote_empty_ingestion_artifacts(
    db: Session, job: IngestionJob, message: str, ctx: AuditContext, *, error_code: str
) -> None:
    """Stop an empty ingestion from presenting as a finished upload and run."""
    data_source, uploaded_file = _source_upload(db, job)
    if data_source is None:
        return
    if uploaded_file is not None and uploaded_file.status == UploadedFileStatus.PROCESSING:
        uploaded_file.status = UploadedFileStatus.FAILED
        upload_metadata = dict(uploaded_file.upload_metadata or {})
        upload_metadata["ingestion_error"] = message
        upload_metadata["ingestion_error_code"] = error_code
        uploaded_file.upload_metadata = upload_metadata

    run = db.get(Run, data_source.run_id)
    if run is None:
        return
    run_metadata = _run_metadata(run)
    if publish_run_status(
        db,
        run,
        ctx,
        source=RunStatus.COMPLETED,
        target=RunStatus.DRAFT,
        alongside={
            RUN_INGESTION_INCOMPLETE_KEY: (
                bool(run_metadata.get(RUN_INGESTION_INCOMPLETE_KEY, False)),
                True,
            )
        },
    ):
        run_metadata[RUN_INGESTION_INCOMPLETE_KEY] = True
        run.run_metadata = run_metadata


def restore_demoted_ingestion_artifacts(db: Session, job: IngestionJob, ctx: AuditContext) -> None:
    """Undo a demotion once a rerun curated data for the same source."""
    data_source, uploaded_file = _source_upload(db, job)
    if data_source is None:
        return
    if uploaded_file is not None and uploaded_file.status == UploadedFileStatus.FAILED:
        _clear_upload_failure(uploaded_file, UploadedFileStatus.COMPLETED)

    run = db.get(Run, data_source.run_id)
    if run is None:
        return
    run_metadata = _run_metadata(run)
    if not run_metadata.get(RUN_INGESTION_INCOMPLETE_KEY, False):
        return
    if not publish_run_status(
        db,
        run,
        ctx,
        source=RunStatus.DRAFT,
        target=RunStatus.COMPLETED,
        alongside={RUN_INGESTION_INCOMPLETE_KEY: (True, False)},
    ):
        status = db.scalar(select(Run.status).where(Run.id == run.id))
        if status != RunStatus.COMPLETED:
            logger.warning(
                "Run %s is %s, not draft, when a rerun could restore it; it stays "
                "marked ingestion_incomplete",
                run.id,
                status,
            )
            return
        log_event(
            db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id=str(run.id),
            before={"status": status, RUN_INGESTION_INCOMPLETE_KEY: True},
            after={"status": status, RUN_INGESTION_INCOMPLETE_KEY: False},
            workspace_id=run.workspace_id,
            strict=True,
        )
    run_metadata.pop(RUN_INGESTION_INCOMPLETE_KEY)
    run.run_metadata = run_metadata
