"""Validate and stage a deferred upload binding in the worker's science transaction."""

from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.authorization import (
    assert_command_credential_current,
    assert_live_workspace_authority,
    workspace_not_found,
)
from app.core.capabilities import require_capability_enabled
from app.core.commands import versioned_etag
from app.models.domain import (
    DataSource,
    UploadedFile,
    ExperimentDesignUnit,
    ExperimentUnitBinding,
    IngestionJob,
    IngestionUploadDestination,
    Run,
)
from app.schemas.auth import Principal
from app.schemas.upload_destination import BoundUploadDestination, UploadDestination
from app.services.audit_context import AuditContext
from app.services.command_receipts import (
    CommandContext,
    CommandRequest,
    PreconditionFailedError,
)
from app.services.curation_errors import CodedCurationError
from app.services.experiment_membership import bind_executions
from app.services.experiments import assert_experiment_editable, visible_experiment
from app.services.initiating_authority import restore_initiating_authority


class UploadDestinationError(CodedCurationError):
    """The initiating authority or planned destination no longer permits publication."""

    code = "upload_destination_unavailable"


@dataclass(frozen=True)
class PreparedUploadDestination:
    """Already-locked destination and authority, held until scientific publication."""

    context: CommandContext
    destination: UploadDestination


def check_destination_visibility(
    db: Session, workspace_id: UUID, destination: UploadDestination
) -> None:
    """Hide foreign parents and units before role checks or receipt lookup."""
    visible_experiment(db, workspace_id, destination.experiment_id)
    if (
        db.query(ExperimentDesignUnit.id)
        .filter(
            ExperimentDesignUnit.id == destination.unit_id,
            ExperimentDesignUnit.experiment_id == destination.experiment_id,
            ExperimentDesignUnit.workspace_id == workspace_id,
        )
        .first()
        is None
    ):
        raise workspace_not_found("Design unit not found")


def lock_destination(
    db: Session,
    *,
    workspace_id: UUID,
    destination: UploadDestination,
    precondition: str | None,
    run_id: UUID | None = None,
    data_source_id: UUID | None = None,
):
    """Lock parent, queued source/file/run, and unit before worker science or audit."""
    experiment = visible_experiment(db, workspace_id, destination.experiment_id, lock=True)
    assert_experiment_editable(experiment, precondition)
    if run_id is not None:
        source = (
            db.query(DataSource)
            .filter(
                DataSource.id == data_source_id,
                DataSource.run_id == run_id,
                DataSource.workspace_id == workspace_id,
            )
            .populate_existing()
            .with_for_update()
            .one_or_none()
        )
        if source is None or source.uploaded_file_id is None:
            raise workspace_not_found("Upload source not found")
        uploaded_file = (
            db.query(UploadedFile.id)
            .filter(
                UploadedFile.id == source.uploaded_file_id,
                UploadedFile.workspace_id == workspace_id,
            )
            .with_for_update()
            .one_or_none()
        )
        if uploaded_file is None:
            raise workspace_not_found("Uploaded file not found")
        run = (
            db.query(Run)
            .filter(Run.id == run_id, Run.workspace_id == workspace_id)
            .populate_existing()
            .with_for_update()
            .one_or_none()
        )
        if run is None:
            raise workspace_not_found("Run not found")
        if run.experiment_id is not None or run.status == "archived":
            raise HTTPException(409, detail={"code": "run_home_conflict"})
    unit = (
        db.query(ExperimentDesignUnit)
        .filter(
            ExperimentDesignUnit.id == destination.unit_id,
            ExperimentDesignUnit.experiment_id == destination.experiment_id,
            ExperimentDesignUnit.workspace_id == workspace_id,
        )
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    if unit is None:
        raise workspace_not_found("Design unit not found")
    if unit.retired_at is not None:
        raise HTTPException(409, detail={"code": "unit_retired"})
    if unit.current_run_id is not None:
        raise HTTPException(409, detail={"code": "unit_bound"})
    count = (
        db.query(func.count(Run.id))
        .filter(
            Run.workspace_id == workspace_id,
            Run.experiment_id == experiment.id,
            Run.status != "archived",
        )
        .scalar()
    )
    if count >= 500:
        raise HTTPException(409, detail={"code": "experiment_capacity_exceeded", "limit": 500})
    return experiment


def prepare_upload_destination(
    db: Session,
    *,
    job: IngestionJob,
    intent_id: UUID,
    run_id: UUID,
) -> PreparedUploadDestination:
    """Acquire live authority and domain locks before any worker science or audit lock."""
    intent = db.get(IngestionUploadDestination, intent_id)
    if intent is None or intent.job_id != job.id or intent.run_id != run_id:
        raise UploadDestinationError("Upload destination is unavailable")
    destination = UploadDestination(experiment_id=intent.experiment_id, unit_id=intent.unit_id)
    fields = {
        name: getattr(intent, name)
        for name in (
            "principal_id",
            "principal_type",
            "actor_name",
            "credential_kind",
            "session_id",
            "credential_expires_at",
            "api_key_fingerprint",
        )
    }
    try:
        actor = restore_initiating_authority(db, workspace_id=intent.workspace_id, fields=fields)
        assert_live_workspace_authority(db, actor, "technician")
        require_capability_enabled("planning")
        precondition = versioned_etag(
            "experiment", intent.experiment_id, intent.expected_record_revision
        )
        lock_destination(
            db,
            workspace_id=intent.workspace_id,
            destination=destination,
            precondition=precondition,
            run_id=run_id,
            data_source_id=intent.data_source_id,
        )
    except (HTTPException, PreconditionFailedError) as exc:
        raise UploadDestinationError("Upload destination is unavailable") from exc
    context = CommandContext(
        receipt_id=intent.receipt_id,
        workspace_id=intent.workspace_id,
        actor=actor,
        audit=AuditContext.from_worker(intent.actor_name, job_id=job.id),
        request=CommandRequest(
            operation="experiments.upload_destination",
            idempotency_key=str(intent.id),
            path={"experiment_id": str(intent.experiment_id)},
            body={"bindings": [{"run_id": str(run_id), "unit_id": str(intent.unit_id)}]},
            precondition=precondition,
        ),
    )
    return PreparedUploadDestination(context, destination)


def stage_upload_destination(
    db: Session, prepared: PreparedUploadDestination
) -> BoundUploadDestination:
    """Stage binding, activation, revisions, history and strict audit before parsing."""
    context, destination = prepared.context, prepared.destination
    result = bind_executions(db, context, destination.experiment_id)
    binding = (
        db.query(ExperimentUnitBinding.id)
        .filter(
            ExperimentUnitBinding.workspace_id == context.workspace_id,
            ExperimentUnitBinding.unit_id == destination.unit_id,
            ExperimentUnitBinding.unbound_at.is_(None),
        )
        .one()
    )
    return BoundUploadDestination(
        experiment_id=destination.experiment_id,
        unit_id=destination.unit_id,
        binding_id=binding.id,
        receipt_id=context.receipt_id,
        record_revision=str(result.record_revision),
        context_revision=str(result.context_revision),
    )


def assert_upload_publication_authorized(actor: Principal) -> None:
    """Recheck feature availability and signed expiry immediately before publication."""
    try:
        require_capability_enabled("planning")
        assert_command_credential_current(actor)
    except HTTPException as exc:
        raise UploadDestinationError("Upload destination is unavailable") from exc
