"""The plain upload, as one scoped command: a new run, an attachment or a duplicate answer."""

import logging
import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi import HTTPException, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.api.upload_files import StagedUpload, cleanup_upload_file, publish_staged_upload
from app.api.upload_responses import (
    accepted_upload_response,
    duplicate_upload_response,
    uploaded_file_for_source,
)
from app.api.upload_sources import (
    active_ingestion_job,
    attach_to_existing_run,
    create_run_and_datasource,
    find_duplicate_datasource,
    get_run_or_404,
    is_duplicate_checksum_integrity_error,
    stage_upload_audits,
)
from app.core.authorization import active_workspace, workspace_not_found
from app.core.commands import apply_receipt_headers
from app.models.domain import CommandReceipt, DataSource, IngestionJob, Run, UploadedFile
from app.schemas.auth import Principal
from app.schemas.bioprocess import FileUploadAcceptedResponse, FileUploadResponse
from app.services.command_receipts import (
    CommandContext,
    CommandRequest,
    CommandResult,
    is_command_busy_error,
)
from app.services.source_profiles import approved_layout
from app.services.staged_source_files import claim_staged_file
from app.services.upload_storage import build_durable_upload_path

logger = logging.getLogger(__name__)

PlainUploadResponse = FileUploadAcceptedResponse | FileUploadResponse
_SOURCE_KIND_CONFLICT = {
    "code": "source_kind_conflict",
    "message": "An existing source cannot be reinterpreted as another kind.",
}
_DUPLICATE_JOB = "duplicate_ingestion_job"
_DUPLICATE_SOURCE = "data_source"


def queue_plain_upload(
    *,
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    actor_name: str,
    idempotency_key: str,
    run_id: uuid.UUID | None,
    staged: StagedUpload,
    timezone: str | None,
    force_reprocess: bool,
    enqueue: Callable[..., IngestionJob],
    enqueue_reprocess: Callable[..., IngestionJob],
) -> tuple[PlainUploadResponse, Path | None]:
    """Queue a plain upload or answer its duplicate, returning the published path if any."""
    workspace_id = active_workspace(actor).id
    safe_name, checksum, interpretation = staged.safe_name, staged.checksum, staged.interpretation
    answers: list[PlainUploadResponse] = []
    published: list[Path] = []
    command = CommandRequest(
        operation="uploads.create",
        idempotency_key=idempotency_key,
        path={"run_id": str(run_id)} if run_id is not None else {},
        body={
            "checksum": checksum,
            "filename": safe_name,
            "interpretation": interpretation.as_dict(),
            "file_kind": staged.file_kind,
            "force_reprocess": force_reprocess,
            **staged.references(),
        },
    )

    def check_visibility() -> None:
        if run_id is not None and get_run_or_404(db, str(run_id)).workspace_id != workspace_id:
            raise workspace_not_found()

    def completed_duplicate(source: DataSource, run: Run, log_message: str) -> CommandResult:
        answers.append(
            duplicate_upload_response(
                db=db,
                data_source=source,
                run=run,
                checksum=checksum,
                actor=actor_name,
                fallback_filename=safe_name,
                log_message=log_message,
            )
        )
        return CommandResult(200, _DUPLICATE_SOURCE, source.id, None, None)

    def queued_duplicate(source: DataSource, run: Run, job: IngestionJob) -> CommandResult:
        answers.append(
            accepted_upload_response(
                data_source=source,
                run=run,
                uploaded_file=uploaded_file_for_source(db, source),
                job=job,
                fallback_filename=safe_name,
                is_duplicate=True,
            )
        )
        return CommandResult(202, _DUPLICATE_JOB, job.id, None, None)

    def reprocess(source: DataSource, run: Run) -> CommandResult:
        logger.info(
            "Force reprocessing duplicate upload for run %s; "
            "reusing data source %s for checksum %s (actor=%s)",
            run.id,
            source.id,
            checksum,
            actor_name,
        )
        job = active_ingestion_job(db, source.id)
        if job is None:
            savepoint = db.begin_nested()
            try:
                job = enqueue_reprocess(
                    db,
                    data_source_id=str(source.id),
                    actor=actor_name,
                    workspace_id=workspace_id,
                )
                savepoint.commit()
            except IntegrityError as exc:
                savepoint.rollback()
                job = active_ingestion_job(db, source.id)
                if job is None:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        "Cannot queue reprocessing due to an integrity conflict",
                    ) from exc
        return queued_duplicate(source, run, job)

    def handler(context: CommandContext) -> CommandResult:
        claimed = claim_staged_file(db, workspace_id, staged.staged_file_id)
        if staged.source_profile_revision_id is not None:
            approved_layout(db, workspace_id, staged.source_profile_revision_id, hold=True)
        run: Run | None = None
        if run_id is not None:
            run = (
                db.query(Run)
                .filter(Run.workspace_id == workspace_id, Run.id == run_id)
                .populate_existing()
                .with_for_update()
                .first()
            )
            if run is None:
                raise workspace_not_found()
            if run.timezone is None and interpretation.timezone is not None:
                run.timezone = interpretation.timezone
            duplicate = find_duplicate_datasource(
                db, str(run.id), checksum, interpretation.fingerprint
            )
            if duplicate is not None:
                if duplicate.source_kind != staged.source_kind:
                    raise HTTPException(status_code=409, detail=_SOURCE_KIND_CONFLICT)
                if force_reprocess:
                    return reprocess(duplicate, run)
                job = active_ingestion_job(db, duplicate.id)
                if job is not None:
                    return queued_duplicate(duplicate, run, job)
                return completed_duplicate(
                    duplicate,
                    run,
                    "Skipping duplicate upload for run %s; "
                    "reusing data source %s for checksum %s (actor=%s)",
                )

        savepoint = db.begin_nested()
        try:
            if claimed is not None:
                db.delete(claimed)
            uploaded = UploadedFile(
                id=uuid.UUID(staged.file_id),
                workspace_id=workspace_id,
                filename=safe_name,
                file_size=staged.path.stat().st_size,
                status="processing",
                upload_metadata={
                    "file_kind": staged.file_kind,
                    "timezone": timezone,
                    "interpretation": interpretation.as_dict(),
                },
            )
            db.add(uploaded)
            db.flush()
            if run is None:
                run, source = create_run_and_datasource(
                    db,
                    safe_name=safe_name,
                    interpretation=interpretation,
                    uploaded_file=uploaded,
                    checksum=checksum,
                    workspace_id=workspace_id,
                    source_kind=staged.source_kind,
                    source_profile_revision_id=staged.source_profile_revision_id,
                )
                new_run = True
            else:
                source = attach_to_existing_run(
                    db,
                    run=run,
                    safe_name=safe_name,
                    uploaded_file=uploaded,
                    checksum=checksum,
                    workspace_id=workspace_id,
                    source_kind=staged.source_kind,
                    source_profile_revision_id=staged.source_profile_revision_id,
                    interpretation=interpretation,
                )
                new_run = False
            savepoint.commit()
        except IntegrityError as exc:
            savepoint.rollback()
            if run is None or not is_duplicate_checksum_integrity_error(exc):
                raise
            duplicate = find_duplicate_datasource(
                db, str(run.id), checksum, interpretation.fingerprint
            )
            if duplicate is None:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "Upload conflicted with a concurrent duplicate, but no existing "
                    "data source could be resolved.",
                ) from exc
            return completed_duplicate(
                duplicate,
                run,
                "Resolved concurrent duplicate upload for run %s; "
                "reusing data source %s for checksum %s (actor=%s)",
            )

        stored_path = build_durable_upload_path(
            str(source.id), safe_name, storage_root=staged.storage_root
        )
        staged.created_paths.append(stored_path)
        published.append(stored_path)
        publish_staged_upload(staged.path, stored_path, staged.storage_root)
        uploaded.file_path = f"{source.id}/{safe_name}"
        uploaded.file_size = stored_path.stat().st_size

        try:
            job = enqueue(
                db,
                file_path=str(stored_path),
                data_source_id=str(source.id),
                run_id=str(run.id),
                timezone_name=timezone,
                actor=actor_name,
                workspace_id=workspace_id,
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

        stage_upload_audits(
            db,
            ctx=context.audit,
            workspace_id=workspace_id,
            run=run,
            new_run=new_run,
            uploaded_file=uploaded,
            data_source=source,
            job=job,
            checksum=checksum,
        )
        answers.append(
            accepted_upload_response(
                data_source=source,
                run=run,
                uploaded_file=uploaded,
                fallback_filename=safe_name,
                job=job,
            )
        )
        return CommandResult(202, "ingestion_job", job.id, None, None)

    try:
        outcome = run_scoped_command(
            request,
            db,
            actor,
            command,
            handler=handler,
            check_visibility=check_visibility,
            minimum_role="technician",
            capability=None,
        )
    except BaseException:
        cleanup_upload_file(
            published[0] if published else None,
            workspace_id,
            staged.file_id,
            staged.storage_root,
        )
        raise
    apply_receipt_headers(response, outcome.receipt, replayed=outcome.replayed)
    if outcome.replayed:
        return _replayed_answer(db, workspace_id, outcome.receipt, staged, actor_name), None
    return answers[0], published[0] if published else None


def _owned[Owned: (DataSource, Run)](
    db: Session, model: type[Owned], workspace_id: uuid.UUID, object_id: uuid.UUID
) -> Owned:
    row = db.get(model, object_id)
    if row is None or row.workspace_id != workspace_id:
        raise workspace_not_found()
    return row


def _replayed_answer(
    db: Session,
    workspace_id: uuid.UUID,
    receipt: CommandReceipt,
    staged: StagedUpload,
    actor_name: str,
) -> PlainUploadResponse:
    """Rebuild a committed upload's answer from the rows its receipt names, as they now stand."""
    job = None
    if receipt.result_kind == _DUPLICATE_SOURCE:
        source = _owned(db, DataSource, workspace_id, receipt.result_id)
    else:
        job = db.get(IngestionJob, receipt.result_id)
        if job is None:
            raise workspace_not_found()
        source = _owned(db, DataSource, workspace_id, job.data_source_id)
    run = _owned(db, Run, workspace_id, source.run_id)
    if job is None:
        return duplicate_upload_response(
            db=db,
            data_source=source,
            run=run,
            checksum=staged.checksum,
            actor=actor_name,
            fallback_filename=staged.safe_name,
            log_message="Replaying duplicate upload for run %s; "
            "data source %s for checksum %s (actor=%s)",
        )
    return accepted_upload_response(
        data_source=source,
        run=run,
        uploaded_file=uploaded_file_for_source(db, source),
        job=job,
        fallback_filename=staged.safe_name,
        is_duplicate=receipt.result_kind == _DUPLICATE_JOB,
    )
