"""A run's declared volume source: declaring it, removing it and reading it."""

from collections.abc import Callable, Collection
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.core.clock import transaction_now
from app.core.commands import assert_record_revision
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, MeasurementType, Run, RunVolumeSource, TargetType
from app.schemas.run_volumes import (
    DensityFromConstant,
    DensityFromSeries,
    DensityFromValue,
    EvaporationFromRate,
    EvaporationFromSeries,
    MetricReference,
    RunVolumeSourceDeclare,
    RunVolumeSourceRead,
    RunVolumeSourceResponse,
)
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_commands import locked_run
from app.services.run_data_revisions import bump_run_data_revisions

VOLUME_SOURCE_INVALID = "volume_source_invalid"
_SERIES_KIND = {
    "measured": "volume",
    "weight_over_density": "vessel_mass",
    "controller": "volume",
    "reconstructed": "volume",
}
_DENSITY_FIELDS = (
    "density_form",
    "density_metric_id",
    "density_g_per_l",
    "density_start_hours",
    "density_end_hours",
    "density_source",
)


def _refuse(field: str, message: str) -> Refusal:
    return Refusal(RefusalKind.INVALID, VOLUME_SOURCE_INVALID, message=message, field=field)


def require_metric_kind(
    db: Session,
    metric_id: UUID,
    kinds: Collection[str],
    field: str,
    refuse: Callable[[str, str], Refusal],
) -> MeasurementType:
    """Return the metric or refuse a missing metric or a disallowed quantity kind."""
    metric = db.get(MeasurementType, metric_id)
    if metric is None:
        raise refuse(field, "No metric has this id.")
    if metric.quantity_kind not in kinds:
        expected = " or ".join(sorted(kinds))
        raise refuse(field, f"The metric {metric.code} is not a metric of kind {expected}.")
    return metric


def _density_columns(db: Session, declaration: RunVolumeSourceDeclare) -> dict[str, object]:
    density = declaration.density
    weighed = declaration.source == "weight_over_density"
    if weighed != declaration.broth_mass_tared:
        message = (
            "Weight over density reads a tared broth mass."
            if weighed
            else "Only a weight over density source is tared."
        )
        raise _refuse("broth_mass_tared", message)
    if density is None:
        if weighed:
            raise _refuse("density", "Weight over density needs a density.")
        return {"broth_mass_tared": None, **dict.fromkeys(_DENSITY_FIELDS)}
    if declaration.source == "controller":
        raise _refuse("density", "A controller source cannot declare a density.")
    if isinstance(density, (DensityFromValue, DensityFromConstant)) and density.g_per_l <= 0:
        raise _refuse("density.g_per_l", "A declared density must be positive.")
    match density:
        case DensityFromSeries():
            require_metric_kind(db, density.metric_id, ("density",), "density.metric_id", _refuse)
            columns: dict[str, object] = {"density_metric_id": density.metric_id}
        case DensityFromValue():
            if density.end_hours < density.start_hours:
                raise _refuse("density.end_hours", "The density's range ends before it starts.")
            columns = {
                "density_g_per_l": density.g_per_l,
                "density_start_hours": density.start_hours,
                "density_end_hours": density.end_hours,
            }
        case DensityFromConstant():
            if not density.source.strip():
                raise _refuse("density.source", "A declared density states its source.")
            columns = {"density_g_per_l": density.g_per_l, "density_source": density.source}
    return {
        **dict.fromkeys(_DENSITY_FIELDS),
        "broth_mass_tared": True if weighed else None,
        "density_form": density.form,
        **columns,
    }


def _evaporation_columns(db: Session, declaration: RunVolumeSourceDeclare) -> dict[str, object]:
    rebuilt = declaration.source == "reconstructed"
    if rebuilt != (declaration.gas_and_evaporation is not None):
        message = (
            "Reconstructed volume requires a gas and evaporation declaration."
            if rebuilt
            else "Only reconstructed volume can declare whether gas and evaporation are counted."
        )
        raise _refuse("gas_and_evaporation", message)
    evaporation = declaration.evaporation
    if evaporation is not None and declaration.source == "controller":
        raise _refuse("evaporation", "A controller source cannot declare evaporation.")
    if isinstance(evaporation, EvaporationFromSeries):
        require_metric_kind(
            db,
            evaporation.metric_id,
            ("cumulative_amount_removed",),
            "evaporation.metric_id",
            _refuse,
        )
    return {
        "gas_and_evaporation": declaration.gas_and_evaporation,
        "evaporation_metric_id": (
            evaporation.metric_id if isinstance(evaporation, EvaporationFromSeries) else None
        ),
        "evaporation_g_per_h": (
            evaporation.g_per_h if isinstance(evaporation, EvaporationFromRate) else None
        ),
        "evaporation_source": (
            evaporation.source if isinstance(evaporation, EvaporationFromRate) else None
        ),
    }


def _columns(db: Session, declaration: RunVolumeSourceDeclare) -> dict[str, object]:
    if (declaration.source == "measured") != (declaration.reading is not None):
        raise _refuse("reading", "A measured source, and only a measured one, has a reading.")
    require_metric_kind(
        db, declaration.metric_id, (_SERIES_KIND[declaration.source],), "metric_id", _refuse
    )
    return {
        "source": declaration.source,
        "reading": declaration.reading,
        "metric_id": declaration.metric_id,
        "liquid_fraction": declaration.liquid_fraction,
        **_density_columns(db, declaration),
        **_evaporation_columns(db, declaration),
    }


def _evidence(row: RunVolumeSource | None) -> dict[str, JsonValue] | None:
    if row is None:
        return None
    return {
        "id": str(row.id),
        "source": row.source,
        "reading": row.reading,
        "metric_id": str(row.metric_id),
        "broth_mass_tared": row.broth_mass_tared,
        "density_form": row.density_form,
        "density_metric_id": None if row.density_metric_id is None else str(row.density_metric_id),
        "density_g_per_l": row.density_g_per_l,
        "density_start_hours": row.density_start_hours,
        "density_end_hours": row.density_end_hours,
        "density_source": row.density_source,
        "gas_and_evaporation": row.gas_and_evaporation,
        "evaporation_metric_id": (
            None if row.evaporation_metric_id is None else str(row.evaporation_metric_id)
        ),
        "evaporation_g_per_h": row.evaporation_g_per_h,
        "evaporation_source": row.evaporation_source,
        "liquid_fraction": row.liquid_fraction,
        "actor_name": row.actor_name,
        "declared_at": row.declared_at.isoformat(),
    }


def _locked_declaration(db: Session, run_id: UUID) -> RunVolumeSource | None:
    return db.scalar(
        select(RunVolumeSource).where(RunVolumeSource.run_id == run_id).with_for_update()
    )


def _same(row: RunVolumeSource, columns: dict[str, object]) -> bool:
    return all(getattr(row, name) == value for name, value in columns.items())


def _publish_change(
    db: Session,
    run: Run,
    audit: AuditContext,
    before: RunVolumeSource | None,
    after: RunVolumeSource | None,
) -> int:
    stage_required_audit(
        db,
        ctx=audit,
        action=(
            AuditAction.CREATE
            if before is None
            else AuditAction.DELETE
            if after is None
            else AuditAction.UPDATE
        ),
        target_type=TargetType.RUN_VOLUME_SOURCE,
        target_id=str(run.id),
        before=_evidence(before),
        after=_evidence(after),
        workspace_id=run.workspace_id,
    )
    (revision,) = bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
    return revision.data_revision


def _result(run_id: UUID, data_revision: int) -> CommandResult:
    return CommandResult(
        status_code=200,
        result_kind="run",
        result_id=run_id,
        record_revision=data_revision,
        context_revision=None,
    )


def _locked_volume_run(db: Session, context: CommandContext, run_id: UUID) -> Run:
    run = locked_run(db, context, run_id)
    if context.request.precondition is not None:
        assert_record_revision("run", run.id, run.data_revision, context.request.precondition)
    return run


def declare_volume_source(
    db: Session, context: CommandContext, run_id: UUID, declaration: RunVolumeSourceDeclare
) -> CommandResult:
    """Declare the run's working volume and return its command result."""
    run = _locked_volume_run(db, context, run_id)
    return _result(run.id, record_volume_source(db, run, declaration, context.audit))


def record_volume_source(
    db: Session, run: Run, declaration: RunVolumeSourceDeclare, audit: AuditContext
) -> int:
    """Validate and record the volume declaration for a locked or newly created run.

    Return the data revision. A changed declaration writes one audit row and advances
    the revision. An invalid declaration raises ``volume_source_invalid``.
    """
    if audit.principal_id is None:
        raise ValueError("A volume declaration requires a principal")
    columns = _columns(db, declaration)
    existing = _locked_declaration(db, run.id)
    if existing is not None and _same(existing, columns):
        return run.data_revision
    if existing is not None:
        db.delete(existing)
        db.flush()
    row = RunVolumeSource(
        id=uuid4(),
        workspace_id=run.workspace_id,
        run_id=run.id,
        principal_id=audit.principal_id,
        actor_name=audit.actor_name,
        declared_at=transaction_now(db),
        **columns,
    )
    db.add(row)
    db.flush()
    return _publish_change(db, run, audit, existing, row)


def remove_volume_source(db: Session, context: CommandContext, run_id: UUID) -> CommandResult:
    """Remove the run's declared volume source, so the run has no working volume."""
    run = _locked_volume_run(db, context, run_id)
    existing = _locked_declaration(db, run.id)
    if existing is None:
        return _result(run.id, run.data_revision)
    db.delete(existing)
    db.flush()
    return _result(run.id, _publish_change(db, run, context.audit, existing, None))


def _reference(db: Session, metric_id: UUID) -> MetricReference:
    metric = db.scalars(select(MeasurementType).where(MeasurementType.id == metric_id)).one()
    return MetricReference(id=metric.id, code=metric.code, name=metric.name)


def volume_declaration(row: RunVolumeSource) -> RunVolumeSourceDeclare:
    """Return a stored declaration in the form the declare command takes it."""
    densities = {
        "series": {"form": "series", "metric_id": row.density_metric_id},
        "value": {
            "form": "value",
            "g_per_l": row.density_g_per_l,
            "start_hours": row.density_start_hours,
            "end_hours": row.density_end_hours,
        },
        "constant": {
            "form": "constant",
            "g_per_l": row.density_g_per_l,
            "source": row.density_source,
        },
    }
    evaporation = None
    if row.evaporation_metric_id is not None:
        evaporation = {"form": "series", "metric_id": row.evaporation_metric_id}
    elif row.evaporation_g_per_h is not None:
        evaporation = {
            "form": "constant",
            "g_per_h": row.evaporation_g_per_h,
            "source": row.evaporation_source,
        }
    return RunVolumeSourceDeclare.model_validate(
        {
            "source": row.source,
            "metric_id": row.metric_id,
            "reading": row.reading,
            "broth_mass_tared": bool(row.broth_mass_tared),
            "density": None if row.density_form is None else densities[row.density_form],
            "gas_and_evaporation": row.gas_and_evaporation,
            "evaporation": evaporation,
            "liquid_fraction": row.liquid_fraction,
        }
    )


def read_volume_source(db: Session, workspace_id: UUID, run_id: UUID) -> RunVolumeSourceResponse:
    """Return the run's declared volume source, or none.

    Raises:
        HTTPException: the generic not-found refusal when the run is not in the workspace.
    """
    result = db.execute(
        select(Run.data_revision, RunVolumeSource)
        .outerjoin(RunVolumeSource)
        .where(Run.workspace_id == workspace_id, Run.id == run_id)
    ).one_or_none()
    if result is None:
        raise workspace_not_found()
    revision, row = result
    if row is None:
        return RunVolumeSourceResponse(run_id=run_id, data_revision=revision, volume_source=None)
    declared = volume_declaration(row)
    density = declared.density
    return RunVolumeSourceResponse(
        run_id=run_id,
        data_revision=revision,
        volume_source=RunVolumeSourceRead(
            source=declared.source,
            metric=_reference(db, declared.metric_id),
            reading=declared.reading,
            broth_mass_tared=declared.broth_mass_tared,
            density=density,
            density_metric=(
                _reference(db, density.metric_id)
                if isinstance(density, DensityFromSeries)
                else None
            ),
            gas_and_evaporation=declared.gas_and_evaporation,
            evaporation=declared.evaporation,
            evaporation_metric=(
                _reference(db, declared.evaporation.metric_id)
                if isinstance(declared.evaporation, EvaporationFromSeries)
                else None
            ),
            liquid_fraction=declared.liquid_fraction,
            actor_name=row.actor_name,
            declared_at=row.declared_at,
        ),
    )
