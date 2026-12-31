"""An upload queued for an existing planned unit, as one scoped command."""

import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi import Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.api.upload_files import (
    StagedUpload,
    UploadRequest,
    cleanup_upload_file,
    new_uploaded_file,
    publish_uploaded_file,
)
from app.api.upload_sources import create_run_and_datasource, queue_ingestion
from app.auth import active_workspace, apply_receipt_headers
from app.models.domain import (
    AuditAction,
    DataSource,
    Experiment,
    IngestionJob,
    IngestionUploadDestination,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.upload_destination import UploadDestination, UploadDestinationAccepted
from app.services.audit import log_event
from app.services.command_receipts import (
    CommandContext,
    CommandOutcome,
    CommandRequest,
    CommandResult,
    ExperimentResultReference,
    replay_retry,
)
from app.services.initiating_authority import initiating_authority_fields
from app.services.source_profiles import check_upload_revision
from app.services.staged_source_files import claim_staged_file, new_run_name
from app.services.upload_destination import check_destination_visibility, lock_destination

_OPERATION = "experiments.upload_destination"


def queue_destination_ingestion(
    enqueue: Callable[..., IngestionJob],
    db: Session,
    context: CommandContext,
    *,
    stored_path: Path,
    source: DataSource,
    timezone: str | None,
    experiment: Experiment,
    unit_id: uuid.UUID,
    receipt_id: uuid.UUID | None = None,
    expected_record_revision: int | None = None,
) -> IngestionJob:
    """Queue a new source's ingestion with the intent its worker binds to a planned unit.

    The intent names the command's receipt and expects the experiment at its revision
    when the command commits, unless it is given the receipt of the batch that planned it
    and the revision the batch saw.
    """
    intent_id = uuid.uuid4()
    job = queue_ingestion(
        enqueue,
        db,
        context,
        stored_path=stored_path,
        source=source,
        actor_name=context.audit.actor_name,
        timezone=timezone,
        destination_intent_id=intent_id,
    )
    db.add(
        IngestionUploadDestination(
            id=intent_id,
            workspace_id=context.workspace_id,
            job_id=job.id,
            data_source_id=source.id,
            run_id=source.run_id,
            experiment_id=experiment.id,
            unit_id=unit_id,
            receipt_id=receipt_id or context.receipt_id,
            expected_record_revision=(
                experiment.record_revision
                if expected_record_revision is None
                else expected_record_revision
            ),
            **initiating_authority_fields(context.actor),
        )
    )
    return job


def _destination_request(
    upload: UploadRequest,
    *,
    destination: UploadDestination,
    idempotency_key: str,
    if_match: str | None,
) -> CommandRequest:
    return CommandRequest(
        operation=_OPERATION,
        idempotency_key=idempotency_key,
        path={"destination": destination.model_dump(mode="json")},
        body={
            "checksum": upload.checksum,
            "filename": upload.safe_name,
            "interpretation": upload.interpretation.as_dict(),
            "file_kind": upload.file_kind,
            **upload.references(),
        },
        precondition=if_match,
    )


def _accepted(
    response: Response, outcome: CommandOutcome, destination: UploadDestination
) -> UploadDestinationAccepted:
    receipt = outcome.receipt
    job_id = receipt.result_id
    if job_id is None:
        raise ValueError(f"Destination upload receipt {receipt.id} names no job")
    apply_receipt_headers(response, receipt, replayed=outcome.replayed)
    return UploadDestinationAccepted(
        receipt_id=receipt.id,
        job_id=job_id,
        destination=destination,
        expected_record_revision=str(receipt.result_record_revision),
        expected_context_revision=str(receipt.result_context_revision),
    )


def replay_destination_upload(
    *,
    response: Response,
    db: Session,
    actor: Principal,
    destination: UploadDestination,
    idempotency_key: str,
    if_match: str | None,
    upload: Callable[[], UploadRequest],
) -> UploadDestinationAccepted | None:
    """Answer a retry of a committed destination upload from its receipt, before storing it."""
    outcome = replay_retry(
        db,
        actor=actor,
        minimum_role="technician",
        capability=None,
        operation=_OPERATION,
        idempotency_key=idempotency_key,
        request=lambda: _destination_request(
            upload(), destination=destination, idempotency_key=idempotency_key, if_match=if_match
        ),
        check_visibility=lambda: check_destination_visibility(
            db, active_workspace(actor).id, destination
        ),
    )
    return None if outcome is None else _accepted(response, outcome, destination)


def queue_destination_upload(
    *,
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    destination: UploadDestination,
    idempotency_key: str,
    if_match: str | None,
    staged: StagedUpload,
    enqueue: Callable[..., IngestionJob],
) -> tuple[UploadDestinationAccepted, Path | None]:
    """Queue an upload bound for a planned unit, returning the published path if any."""
    stored_path: Path | None = None
    committed = False
    workspace_id = active_workspace(actor).id
    safe_name, interpretation = staged.safe_name, staged.interpretation
    command = _destination_request(
        staged, destination=destination, idempotency_key=idempotency_key, if_match=if_match
    )

    def handler(context: CommandContext) -> CommandResult:
        nonlocal stored_path
        experiment = lock_destination(
            db,
            workspace_id=workspace_id,
            destination=destination,
            precondition=if_match,
        )
        claimed = claim_staged_file(db, workspace_id, staged.staged_file_id)
        if staged.source_profile_revision_id is not None:
            check_upload_revision(
                db, workspace_id, staged.source_profile_revision_id, staged.checksum, staged.path
            )
        run_name = new_run_name(db, safe_name, staged.source_profile_revision_id, claimed)
        if claimed is not None:
            db.delete(claimed)
        uploaded = new_uploaded_file(db, staged, workspace_id, interpretation.timezone)
        run, source = create_run_and_datasource(
            db,
            safe_name=safe_name,
            interpretation=interpretation,
            uploaded_file=uploaded,
            checksum=staged.checksum,
            workspace_id=workspace_id,
            source_kind=staged.source_kind,
            source_profile_revision_id=staged.source_profile_revision_id,
            run_name=run_name,
        )
        stored_path = publish_uploaded_file(staged, uploaded)
        job = queue_destination_ingestion(
            enqueue,
            db,
            context,
            stored_path=stored_path,
            source=source,
            timezone=interpretation.timezone,
            experiment=experiment,
            unit_id=destination.unit_id,
        )
        for target_type, target_id, after in (
            (TargetType.RUN, run.id, {"name": run.name, "status": run.status}),
            (
                TargetType.UPLOAD,
                uploaded.id,
                {
                    "filename": safe_name,
                    "run_id": str(run.id),
                    "data_source_id": str(source.id),
                    "job_id": str(job.id),
                },
            ),
        ):
            log_event(
                db,
                ctx=context.audit,
                action=AuditAction.CREATE,
                target_type=target_type,
                target_id=str(target_id),
                after=after,
                workspace_id=workspace_id,
                strict=True,
            )
        return CommandResult(
            202,
            "ingestion_job",
            job.id,
            experiment.record_revision,
            experiment.context_revision,
            experiment.id,
            (
                ExperimentResultReference(
                    experiment.id,
                    experiment.record_revision,
                    experiment.context_revision,
                ),
            ),
        )

    try:
        outcome = run_scoped_command(
            request,
            db,
            actor,
            command,
            handler=handler,
            check_visibility=lambda: check_destination_visibility(db, workspace_id, destination),
            minimum_role="technician",
            capability=None,
        )
        committed = not outcome.replayed
        return _accepted(response, outcome, destination), stored_path
    finally:
        if not committed:
            cleanup_upload_file(stored_path, workspace_id, staged.file_id, staged.storage_root)
