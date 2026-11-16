"""An upload queued for an existing planned unit, as one scoped command."""

import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi import Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.api.upload_files import StagedUpload, cleanup_upload_file, publish_staged_upload
from app.api.upload_sources import create_run_and_datasource
from app.core.authorization import active_workspace
from app.core.commands import apply_receipt_headers
from app.models.domain import (
    AuditAction,
    IngestionJob,
    IngestionUploadDestination,
    TargetType,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.upload_destination import UploadDestination, UploadDestinationAccepted
from app.services.audit import log_event
from app.services.command_receipts import (
    CommandRequest,
    CommandResult,
    ExperimentResultReference,
)
from app.services.initiating_authority import initiating_authority_fields
from app.services.source_profiles import approved_layout
from app.services.staged_source_files import claim_staged_file
from app.services.upload_destination import check_destination_visibility, lock_destination
from app.services.upload_storage import build_durable_upload_path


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
    command = CommandRequest(
        operation="experiments.upload_destination",
        idempotency_key=idempotency_key,
        path={"destination": destination.model_dump(mode="json")},
        body={
            "checksum": staged.checksum,
            "filename": safe_name,
            "interpretation": interpretation.as_dict(),
            "file_kind": staged.file_kind,
            **staged.references(),
        },
        precondition=if_match,
    )

    def handler(context):
        nonlocal stored_path
        experiment = lock_destination(
            db,
            workspace_id=workspace_id,
            destination=destination,
            precondition=if_match,
        )
        claimed = claim_staged_file(db, workspace_id, staged.staged_file_id)
        if staged.source_profile_revision_id is not None:
            approved_layout(db, workspace_id, staged.source_profile_revision_id, hold=True)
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
                "timezone": interpretation.timezone,
                "interpretation": interpretation.as_dict(),
            },
        )
        db.add(uploaded)
        db.flush()
        run, source = create_run_and_datasource(
            db,
            safe_name=safe_name,
            interpretation=interpretation,
            uploaded_file=uploaded,
            checksum=staged.checksum,
            workspace_id=workspace_id,
            source_kind=staged.source_kind,
            source_profile_revision_id=staged.source_profile_revision_id,
        )
        stored_path = build_durable_upload_path(
            str(source.id), safe_name, storage_root=staged.storage_root
        )
        staged.created_paths.append(stored_path)
        publish_staged_upload(staged.path, stored_path, staged.storage_root)
        uploaded.file_path = f"{source.id}/{safe_name}"
        intent_id = uuid.uuid4()
        job = enqueue(
            db,
            file_path=str(stored_path),
            data_source_id=str(source.id),
            run_id=str(run.id),
            timezone_name=interpretation.timezone,
            actor=context.audit.actor_name,
            workspace_id=workspace_id,
            destination_intent_id=intent_id,
        )
        db.add(
            IngestionUploadDestination(
                id=intent_id,
                workspace_id=workspace_id,
                job_id=job.id,
                data_source_id=source.id,
                run_id=run.id,
                experiment_id=experiment.id,
                unit_id=destination.unit_id,
                receipt_id=context.receipt_id,
                expected_record_revision=experiment.record_revision,
                **initiating_authority_fields(actor),
            )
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
            check_visibility=lambda: check_destination_visibility(
                db, workspace_id, destination
            ),
            minimum_role="technician",
            capability="planning",
        )
        committed = not outcome.replayed
        receipt = outcome.receipt
        apply_receipt_headers(response, receipt, replayed=outcome.replayed)
        payload = UploadDestinationAccepted(
            receipt_id=receipt.id,
            job_id=receipt.result_id,
            destination=destination,
            expected_record_revision=str(receipt.result_record_revision),
            expected_context_revision=str(receipt.result_context_revision),
        )
        return payload, stored_path
    finally:
        if not committed:
            cleanup_upload_file(stored_path, workspace_id, staged.file_id, staged.storage_root)
