"""The plain upload: a new run, an attachment to a visible run, or a duplicate answer."""

import logging
import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi import HTTPException, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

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
from app.core.authorization import workspace_not_found
from app.models.domain import IngestionJob, Run, UploadedFile
from app.schemas.bioprocess import FileUploadAcceptedResponse, FileUploadResponse
from app.services.audit_context import AuditContext
from app.services.upload_storage import build_durable_upload_path

logger = logging.getLogger(__name__)

PlainUploadResponse = FileUploadAcceptedResponse | FileUploadResponse


def queue_plain_upload(
    *,
    db: Session,
    response: Response,
    ctx: AuditContext,
    actor_name: str,
    workspace_id: uuid.UUID,
    existing_run: Run | None,
    staged: StagedUpload,
    timezone: str | None,
    force_reprocess: bool,
    enqueue: Callable[..., IngestionJob],
    enqueue_reprocess: Callable[..., IngestionJob],
) -> tuple[PlainUploadResponse, Path | None]:
    """Queue a plain upload or answer its duplicate, returning the published path if any."""
    safe_name, checksum, interpretation = staged.safe_name, staged.checksum, staged.interpretation
    stored_file_path: Path | None = None
    try:
        existing_run_id = str(existing_run.id) if existing_run is not None else None
        if (
            existing_run is not None
            and existing_run.timezone is None
            and interpretation.timezone is not None
        ):
            existing_run.timezone = interpretation.timezone

        existing_duplicate = None
        if existing_run is not None:
            existing_duplicate = find_duplicate_datasource(
                db,
                str(existing_run.id),
                checksum,
                interpretation.fingerprint,
            )

        if existing_duplicate is not None and existing_duplicate.source_kind != staged.source_kind:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "source_kind_conflict",
                    "message": "An existing source cannot be reinterpreted as another kind.",
                },
            )

        if existing_duplicate is not None and not force_reprocess:
            active_job = active_ingestion_job(db, existing_duplicate.id)
            if active_job is not None:
                existing_file = uploaded_file_for_source(db, existing_duplicate)
                db.commit()
                return accepted_upload_response(
                    data_source=existing_duplicate,
                    run=existing_run,
                    uploaded_file=existing_file,
                    job=active_job,
                    fallback_filename=safe_name,
                    is_duplicate=True,
                ), None
            payload = duplicate_upload_response(
                db=db,
                data_source=existing_duplicate,
                run=existing_run,
                checksum=checksum,
                actor=actor_name,
                fallback_filename=safe_name,
                log_message=(
                    "Skipping duplicate upload for run %s; "
                    "reusing data source %s for checksum %s (actor=%s)"
                ),
            )
            response.status_code = status.HTTP_200_OK
            db.commit()
            return payload, None

        if existing_duplicate is not None and force_reprocess:
            existing_file = uploaded_file_for_source(db, existing_duplicate)
            logger.info(
                "Force reprocessing duplicate upload for run %s; "
                "reusing data source %s for checksum %s (actor=%s)",
                existing_run.id,
                existing_duplicate.id,
                checksum,
                actor_name,
            )
            active_job = active_ingestion_job(db, existing_duplicate.id)
            try:
                if active_job is not None:
                    job = active_job
                else:
                    job = enqueue_reprocess(
                        db,
                        data_source_id=str(existing_duplicate.id),
                        actor=actor_name,
                        workspace_id=workspace_id,
                    )
                response.status_code = status.HTTP_202_ACCEPTED
                db.commit()
            except IntegrityError as exc:
                db.rollback()
                active_job = active_ingestion_job(db, existing_duplicate.id)
                if active_job is None:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        "Cannot queue reprocessing due to an integrity conflict",
                    ) from exc
                job = active_job
                response.status_code = status.HTTP_202_ACCEPTED
            return accepted_upload_response(
                data_source=existing_duplicate,
                run=existing_run,
                uploaded_file=existing_file,
                job=job,
                fallback_filename=safe_name,
                is_duplicate=True,
            ), None

        db_file = UploadedFile(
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
        db.add(db_file)
        db.flush()

        if existing_run is None:
            db_run, db_data_source = create_run_and_datasource(
                db,
                safe_name=safe_name,
                interpretation=interpretation,
                uploaded_file=db_file,
                checksum=checksum,
                workspace_id=workspace_id,
                source_kind=staged.source_kind,
            )
        else:
            db_run = existing_run
            try:
                db_data_source = attach_to_existing_run(
                    db,
                    run=db_run,
                    safe_name=safe_name,
                    uploaded_file=db_file,
                    checksum=checksum,
                    workspace_id=workspace_id,
                    source_kind=staged.source_kind,
                    interpretation=interpretation,
                )
            except IntegrityError as exc:
                if not is_duplicate_checksum_integrity_error(exc):
                    raise

                db.rollback()
                db_run = get_run_or_404(db, existing_run_id)
                if db_run.workspace_id != workspace_id:
                    raise workspace_not_found()
                existing_duplicate = find_duplicate_datasource(
                    db,
                    existing_run_id,
                    checksum,
                    interpretation.fingerprint,
                )
                if existing_duplicate is None:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        "Upload conflicted with a concurrent duplicate, but no existing "
                        "data source could be resolved.",
                    ) from exc

                payload = duplicate_upload_response(
                    db=db,
                    data_source=existing_duplicate,
                    run=db_run,
                    checksum=checksum,
                    actor=actor_name,
                    fallback_filename=safe_name,
                    log_message=(
                        "Resolved concurrent duplicate upload for run %s; "
                        "reusing data source %s for checksum %s (actor=%s)"
                    ),
                )
                response.status_code = status.HTTP_200_OK
                db.commit()
                return payload, None

        stored_file_path = build_durable_upload_path(
            str(db_data_source.id), safe_name, storage_root=staged.storage_root
        )
        staged.created_paths.append(stored_file_path)
        publish_staged_upload(staged.path, stored_file_path, staged.storage_root)
        db_file.file_path = f"{db_data_source.id}/{safe_name}"
        db_file.file_size = stored_file_path.stat().st_size

        queued_source_id = db_data_source.id
        try:
            job = enqueue(
                db,
                file_path=str(stored_file_path),
                data_source_id=str(db_data_source.id),
                run_id=str(db_run.id),
                timezone_name=timezone,
                actor=actor_name,
                workspace_id=workspace_id,
            )
        except Exception as exc:
            correlation_id = str(uuid.uuid4())
            logger.exception(
                "Ingestion queue creation failed for data source %s (correlation_id=%s)",
                queued_source_id,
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
            ctx=ctx,
            workspace_id=workspace_id,
            run=db_run,
            new_run=existing_run is None,
            uploaded_file=db_file,
            data_source=db_data_source,
            job=job,
            checksum=checksum,
        )
        response_payload = accepted_upload_response(
            data_source=db_data_source,
            run=db_run,
            uploaded_file=db_file,
            fallback_filename=safe_name,
            job=job,
        )
        db.commit()
        return response_payload, stored_file_path
    except BaseException:
        db.rollback()
        cleanup_upload_file(stored_file_path, workspace_id, staged.file_id, staged.storage_root)
        raise
