"""The plain upload, as one scoped command: a new run, an attachment or a duplicate answer."""

import logging
import uuid
from collections.abc import Callable
from functools import cache
from pathlib import Path

from fastapi import HTTPException, Request, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.api.ingestion_queue import active_ingestion_job
from app.api.upload_files import (
    StagedUpload,
    UploadRequest,
    cleanup_upload_file,
    new_uploaded_file,
    publish_uploaded_file,
)
from app.api.upload_responses import (
    accepted_upload_response,
    duplicate_upload_response,
    uploaded_file_for_source,
)
from app.api.upload_sources import (
    attach_to_existing_run,
    create_run_and_datasource,
    find_duplicate_datasource,
    get_run_or_404,
    is_duplicate_checksum_integrity_error,
    queue_ingestion,
    refuse_reinterpreted_source,
    stage_upload_audits,
)
from app.auth import active_workspace, apply_receipt_headers, workspace_not_found
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import CommandReceipt, DataSource, IngestionJob, Run
from app.schemas.auth import Principal
from app.schemas.bioprocess import FileUploadAcceptedResponse, FileUploadResponse
from app.services.command_receipts import (
    CommandContext,
    CommandRequest,
    CommandResult,
    replay_retry,
)
from app.services.run_drafts import taken_names
from app.services.source_profiles import check_upload_revision
from app.services.staged_source_files import claim_staged_file, new_run_name

logger = logging.getLogger(__name__)

PlainUploadResponse = FileUploadAcceptedResponse | FileUploadResponse
_SOURCE_KIND_CONFLICT = {
    "code": "source_kind_conflict",
    "message": "An existing source cannot be reinterpreted as another kind.",
}
_DUPLICATE_JOB = "duplicate_ingestion_job"
_DUPLICATE_SOURCE = "data_source"
_OPERATION = "uploads.create"


def _plain_request(
    upload: UploadRequest,
    *,
    idempotency_key: str,
    run_id: uuid.UUID | None,
    force_reprocess: bool,
) -> CommandRequest:
    return CommandRequest(
        operation=_OPERATION,
        idempotency_key=idempotency_key,
        path={"run_id": str(run_id)} if run_id is not None else {},
        body={
            "checksum": upload.checksum,
            "filename": upload.safe_name,
            "interpretation": upload.interpretation.as_dict(),
            "file_kind": upload.file_kind,
            "force_reprocess": force_reprocess,
            **upload.references(),
        },
    )


def _check_run_visible(db: Session, workspace_id: uuid.UUID, run_id: uuid.UUID | None) -> None:
    if run_id is not None and get_run_or_404(db, str(run_id)).workspace_id != workspace_id:
        raise workspace_not_found()


def replay_plain_upload(
    *,
    response: Response,
    db: Session,
    actor: Principal,
    actor_name: str,
    idempotency_key: str,
    run_id: uuid.UUID | None,
    force_reprocess: bool,
    upload: Callable[[], UploadRequest],
) -> PlainUploadResponse | None:
    """Answer a retry of a committed plain upload from its receipt, before its bytes are stored."""
    sent = cache(upload)
    outcome = replay_retry(
        db,
        actor=actor,
        minimum_role="technician",
        capability=None,
        operation=_OPERATION,
        idempotency_key=idempotency_key,
        request=lambda: _plain_request(
            sent(),
            idempotency_key=idempotency_key,
            run_id=run_id,
            force_reprocess=force_reprocess,
        ),
        check_visibility=lambda: _check_run_visible(db, active_workspace(actor).id, run_id),
    )
    if outcome is None:
        return None
    apply_receipt_headers(response, outcome.receipt, replayed=True)
    return _replayed_answer(db, active_workspace(actor).id, outcome.receipt, sent(), actor_name)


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
    enqueue_reprocess: Callable[[Session, CommandContext, DataSource], IngestionJob],
) -> tuple[PlainUploadResponse, Path | None]:
    """Queue a plain upload or answer its duplicate, returning the published path if any."""
    workspace_id = active_workspace(actor).id
    safe_name, checksum, interpretation = staged.safe_name, staged.checksum, staged.interpretation
    answers: list[PlainUploadResponse] = []
    published: list[Path] = []
    command = _plain_request(
        staged, idempotency_key=idempotency_key, run_id=run_id, force_reprocess=force_reprocess
    )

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
                db=db,
                data_source=source,
                run=run,
                uploaded_file=uploaded_file_for_source(db, source),
                job=job,
                fallback_filename=safe_name,
                is_duplicate=True,
            )
        )
        return CommandResult(202, _DUPLICATE_JOB, job.id, None, None)

    def reprocess(source: DataSource, run: Run, context: CommandContext) -> CommandResult:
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
                job = enqueue_reprocess(db, context, source)
                savepoint.commit()
            except IntegrityError as exc:
                savepoint.rollback()
                job = active_ingestion_job(db, source.id)
                if job is None:
                    raise Refusal(
                        RefusalKind.CONFLICT,
                        "reprocess_conflict",
                        message="Cannot queue reprocessing due to an integrity conflict",
                    ) from exc
        return queued_duplicate(source, run, job)

    def handler(context: CommandContext) -> CommandResult:
        claimed = claim_staged_file(db, workspace_id, staged.staged_file_id)
        if staged.source_profile_revision_id is not None:
            check_upload_revision(
                db, workspace_id, staged.source_profile_revision_id, staged.checksum, staged.path
            )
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
                    refuse_reinterpreted_source(db, run.id, checksum, interpretation.fingerprint)
                    return reprocess(duplicate, run, context)
                job = active_ingestion_job(db, duplicate.id)
                if job is not None:
                    return queued_duplicate(duplicate, run, job)
                return completed_duplicate(
                    duplicate,
                    run,
                    "Skipping duplicate upload for run %s; "
                    "reusing data source %s for checksum %s (actor=%s)",
                )

        if staged.new_run_name is not None and taken_names(db, workspace_id, {staged.new_run_name}):
            raise Refusal(RefusalKind.CONFLICT, "run_name_taken")
        savepoint = db.begin_nested()
        try:
            run_name = staged.new_run_name or new_run_name(
                db, safe_name, staged.source_profile_revision_id, claimed
            )
            if claimed is not None:
                db.delete(claimed)
            uploaded = new_uploaded_file(db, staged, workspace_id, timezone)
            if run is None:
                run, source = create_run_and_datasource(
                    db,
                    drop_created=staged.new_run_name is not None,
                    safe_name=safe_name,
                    interpretation=interpretation,
                    uploaded_file=uploaded,
                    checksum=checksum,
                    workspace_id=workspace_id,
                    source_kind=staged.source_kind,
                    source_profile_revision_id=staged.source_profile_revision_id,
                    run_name=run_name,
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
                raise Refusal(
                    RefusalKind.CONFLICT,
                    "duplicate_source_unresolved",
                    message="Upload conflicted with a concurrent duplicate, but no existing "
                    "data source could be resolved.",
                ) from exc
            return completed_duplicate(
                duplicate,
                run,
                "Resolved concurrent duplicate upload for run %s; "
                "reusing data source %s for checksum %s (actor=%s)",
            )

        published.append(publish_uploaded_file(staged, uploaded))
        job = queue_ingestion(
            enqueue,
            db,
            context,
            stored_path=published[0],
            source=source,
            actor_name=actor_name,
            timezone=timezone,
        )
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
                db=db,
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
            check_visibility=lambda: _check_run_visible(db, workspace_id, run_id),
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
    upload: UploadRequest,
    actor_name: str,
) -> PlainUploadResponse:
    """Rebuild a committed upload's answer from the rows its receipt names, as they now stand."""
    result_id = receipt.result_id
    if result_id is None:
        raise ValueError(f"Upload receipt {receipt.id} names no result")
    job = None
    if receipt.result_kind == _DUPLICATE_SOURCE:
        source = _owned(db, DataSource, workspace_id, result_id)
    else:
        job = db.get(IngestionJob, result_id)
        if job is None:
            raise workspace_not_found()
        source = _owned(db, DataSource, workspace_id, job.data_source_id)
    run = _owned(db, Run, workspace_id, source.run_id)
    if job is None:
        return duplicate_upload_response(
            db=db,
            data_source=source,
            run=run,
            checksum=upload.checksum,
            actor=actor_name,
            fallback_filename=upload.safe_name,
            log_message="Replaying duplicate upload for run %s; "
            "data source %s for checksum %s (actor=%s)",
        )
    return accepted_upload_response(
        db=db,
        data_source=source,
        run=run,
        uploaded_file=uploaded_file_for_source(db, source),
        job=job,
        fallback_filename=upload.safe_name,
        is_duplicate=receipt.result_kind == _DUPLICATE_JOB,
    )
