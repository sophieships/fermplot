"""Read, declare, replace, and remove run calibrations."""

from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import transaction_now
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import AuditAction, MeasurementType, Run, RunCalibration, TargetType
from app.schemas.do_calibration import DOCalibrationDeclare
from app.schemas.ph_calibration import PHCalibrationDeclare
from app.schemas.run_calibrations import (
    RunCalibrationDeclare,
    RunCalibrationRead,
    RunCalibrationsResponse,
)
from app.schemas.run_volumes import MetricReference
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_commands import locked_run, visible_run
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_volume_sources import require_metric_kind

CALIBRATION_INVALID = "calibration_invalid"


def calibration_read(row: RunCalibration, metric: MeasurementType) -> RunCalibrationRead:
    """Return a calibration with its metric's catalog reference."""
    return RunCalibrationRead(
        id=row.id,
        metric=MetricReference.model_validate(metric, from_attributes=True),
        g_per_l_per_unit=row.g_per_l_per_unit,
        note=row.note,
        actor_name=row.actor_name,
        declared_at=row.declared_at,
    )


def read_calibrations(db: Session, workspace_id: UUID, run_id: UUID) -> RunCalibrationsResponse:
    """List a visible run's calibrations in metric code order."""
    run = visible_run(db, workspace_id, run_id)
    rows = db.execute(
        select(RunCalibration, MeasurementType)
        .join(MeasurementType, MeasurementType.id == RunCalibration.metric_id)
        .where(RunCalibration.run_id == run.id, RunCalibration.workspace_id == workspace_id)
        .order_by(MeasurementType.code)
    )
    return RunCalibrationsResponse(
        calibrations=[calibration_read(row, metric) for row, metric in rows]
    )


def _refuse(field: str, message: str) -> Refusal:
    return Refusal(RefusalKind.INVALID, CALIBRATION_INVALID, message=message, field=field)


def _declared(db: Session, run: Run, metric_id: UUID) -> RunCalibration | None:
    return db.scalar(
        select(RunCalibration).where(
            RunCalibration.run_id == run.id,
            RunCalibration.workspace_id == run.workspace_id,
            RunCalibration.metric_id == metric_id,
        )
    )


def _evidence(row: RunCalibration | None) -> dict[str, JsonValue] | None:
    if row is None:
        return None
    return {
        "id": str(row.id),
        "run_id": str(row.run_id),
        "metric_id": str(row.metric_id),
        "g_per_l_per_unit": row.g_per_l_per_unit,
        "note": row.note,
        "actor_name": row.actor_name,
        "declared_at": row.declared_at.isoformat(),
    }


def _result(
    db: Session,
    context: CommandContext,
    run: Run,
    before: RunCalibration | None,
    after: RunCalibration | None,
) -> CommandResult:
    data_revision = run.data_revision
    if (calibration := after if after is not None else before) is not None:
        stage_required_audit(
            db,
            ctx=context.audit,
            action=(
                AuditAction.CREATE
                if before is None
                else AuditAction.DELETE
                if after is None
                else AuditAction.UPDATE
            ),
            target_type=TargetType.RUN_CALIBRATION,
            target_id=str(calibration.id),
            before=_evidence(before),
            after=_evidence(after),
            workspace_id=run.workspace_id,
        )
        (revision,) = bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
        data_revision = revision.data_revision
    return CommandResult(
        status_code=200,
        result_kind="run",
        result_id=run.id,
        record_revision=data_revision,
        context_revision=None,
    )


def declare_calibration(
    db: Session,
    context: CommandContext,
    run_id: UUID,
    metric_id: UUID,
    declaration: RunCalibrationDeclare,
) -> CommandResult:
    """Declare a factor for an optical density metric or replace its changed declaration."""
    run = locked_run(db, context, run_id)
    require_metric_kind(db, metric_id, ("optical_density",), "metric_id", _refuse)
    if declaration.g_per_l_per_unit <= 0:
        raise _refuse("g_per_l_per_unit", "A factor is greater than zero.")
    if not declaration.note.strip():
        raise _refuse("note", "Say where the factor comes from.")

    existing = _declared(db, run, metric_id)
    if existing is not None:
        if (existing.g_per_l_per_unit, existing.note) == (
            declaration.g_per_l_per_unit,
            declaration.note,
        ):
            return _result(db, context, run, None, None)
        db.delete(existing)
        db.flush()

    row = RunCalibration(
        id=uuid4(),
        workspace_id=run.workspace_id,
        run_id=run.id,
        metric_id=metric_id,
        g_per_l_per_unit=declaration.g_per_l_per_unit,
        note=declaration.note,
        principal_id=context.actor.id,
        actor_name=context.audit.actor_name,
        declared_at=transaction_now(db),
    )
    db.add(row)
    db.flush()
    return _result(db, context, run, existing, row)


def declare_ph_calibration(
    db: Session, context: CommandContext, run_id: UUID, declaration: PHCalibrationDeclare
) -> CommandResult:
    """Record the inline probe's buffers and advance the run revision when they change."""
    run = locked_run(db, context, run_id)
    previous = run.ph_calibration_buffers
    revision = run.data_revision
    if previous != declaration.buffers:
        run.ph_calibration_buffers = declaration.buffers
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id=str(run.id),
            before={
                "ph_calibration_buffers": None if previous is None else list(map(str, previous))
            },
            after={"ph_calibration_buffers": list(map(str, declaration.buffers))},
            workspace_id=run.workspace_id,
        )
        (updated,) = bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
        revision = updated.data_revision
    return CommandResult(200, "run", run.id, revision, None)


def do_calibration(run: Run) -> DOCalibrationDeclare | None:
    """Read the run's optional dissolved oxygen calibration."""
    stored = run.do_calibration
    return None if stored is None else DOCalibrationDeclare.model_validate(stored)


def declare_do_calibration(
    db: Session, context: CommandContext, run_id: UUID, declaration: DOCalibrationDeclare
) -> CommandResult:
    """Record changed DO calibration conditions and advance the run revision."""
    run = locked_run(db, context, run_id)
    previous, current = run.do_calibration, declaration.model_dump(mode="json")
    revision = run.data_revision
    if previous != current:
        run.do_calibration = current
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id=str(run.id),
            before={"do_calibration": previous},
            after={"do_calibration": current},
            workspace_id=run.workspace_id,
        )
        (updated,) = bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
        revision = updated.data_revision
    return CommandResult(200, "run", run.id, revision, None)


def remove_calibration(
    db: Session, context: CommandContext, run_id: UUID, metric_id: UUID
) -> CommandResult:
    """Remove a run's calibration for the named metric."""
    run = locked_run(db, context, run_id)
    existing = _declared(db, run, metric_id)
    if existing is None:
        raise NotVisible()
    db.delete(existing)
    db.flush()
    return _result(db, context, run, existing, None)
