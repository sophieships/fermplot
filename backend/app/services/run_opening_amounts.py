"""Stage and read a run's zero opening declarations."""

from collections.abc import Collection, Sequence
from uuid import UUID, uuid4

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.core.clock import transaction_now
from app.core.elapsed import elapsed_hours
from app.core.opening_amount_rules import OPENING_ASSAY_MAX_HOURS
from app.core.run_status import RUN_ARCHIVED
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    AssayResult,
    AuditAction,
    MeasurementType,
    Run,
    RunEvent,
    RunOpeningAmount,
    Sample,
    Species,
    TargetType,
)
from app.schemas.run_opening_amounts import RunOpeningAmountDeclare, RunOpeningAmountRead
from app.services.audit import stage_required_audit
from app.services.balance.kernel.record import OpeningContext
from app.services.balance.kernel.refusals import RefusalReason
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiments import experiment_command_result, visible_experiment
from app.services.run_commands import locked_run, visible_run
from app.services.run_data_revisions import bump_run_data_revisions

OPENING_AMOUNT_SPECIES_UNKNOWN = "opening_amount_species_unknown"
OPENING_AMOUNT_RUN_ARCHIVED = "opening_amount_run_archived"


def _declarations(workspace_id: UUID, run_ids: Sequence[UUID]) -> Select[tuple[RunOpeningAmount]]:
    return select(RunOpeningAmount).where(
        RunOpeningAmount.workspace_id == workspace_id, RunOpeningAmount.run_id.in_(run_ids)
    )


def read_opening_amounts(
    db: Session, workspace_id: UUID, run_id: UUID
) -> list[RunOpeningAmountRead]:
    """Return a visible run's declarations in species code order."""
    visible_run(db, workspace_id, run_id)
    rows = db.scalars(_declarations(workspace_id, [run_id]).order_by(RunOpeningAmount.species))
    return [RunOpeningAmountRead.model_validate(row, from_attributes=True) for row in rows]


def run_opening_context(
    db: Session, run_id: UUID, species: Collection[str] | None = None
) -> OpeningContext:
    """Read a run's unique inoculation on its elapsed clock, declarations and substrates."""
    run = db.get_one(Run, run_id)
    count, inoculation = db.execute(
        select(func.count(), func.min(RunEvent.event_ts_utc)).where(
            RunEvent.run_id == run_id, RunEvent.event_kind == "inoculation"
        )
    ).one()
    hours = (
        elapsed_hours(inoculation, run.origin_ts_utc)
        if count == 1 and inoculation is not None and run.origin_ts_utc is not None
        else None
    )
    query = select(Species.code).where(Species.used_by_cells == "yes")
    if species is not None:
        query = query.where(Species.code.in_(species))
    substrates = db.scalars(query)
    declarations = read_opening_amounts(db, run.workspace_id, run_id)
    return OpeningContext(
        run_id,
        hours,
        {row.species: row for row in declarations},
        substrates=frozenset(substrates),
        inoculation_event_count=count,
    )


def check_opening_amount(db: Session, workspace_id: UUID, run_id: UUID, species: str) -> None:
    """Report a missing prerequisite that can be established before input selection."""
    visible_run(db, workspace_id, run_id)
    if db.get(Species, species) is None:
        raise workspace_not_found()
    context = run_opening_context(db, run_id, [species])
    inoculation = context.inoculation_hours
    if inoculation is None:
        raise Refusal(
            RefusalKind.CONFLICT,
            RefusalReason.INOCULATION_EVENT_MISSING,
            inoculation_event_count=context.inoculation_event_count,
        )
    if species in context.declarations or species in context.substrates:
        return
    assay = (
        select(AssayResult.id)
        .join(Sample, Sample.id == AssayResult.sample_id)
        .join(MeasurementType, MeasurementType.id == AssayResult.measurement_type_id)
        .where(
            AssayResult.run_id == run_id,
            MeasurementType.species == species,
            MeasurementType.quantity_kind == "concentration",
            Sample.sample_time_hours.between(inoculation, inoculation + OPENING_ASSAY_MAX_HOURS),
        )
    )
    if db.scalar(select(assay.exists())) is not True:
        raise Refusal(RefusalKind.CONFLICT, RefusalReason.OPENING_AMOUNT_MISSING, species=species)


def _require_unarchived(runs: Sequence[Run]) -> None:
    for run in runs:
        if RUN_ARCHIVED.holds(run.status):
            raise Refusal(RefusalKind.CONFLICT, OPENING_AMOUNT_RUN_ARCHIVED, run_id=str(run.id))


def _species_declarations(
    db: Session, workspace_id: UUID, runs: Sequence[Run], species: str
) -> Sequence[RunOpeningAmount]:
    return db.scalars(
        _declarations(workspace_id, [run.id for run in runs])
        .where(RunOpeningAmount.species == species)
        .execution_options(populate_existing=True)
    ).all()


def _evidence(row: RunOpeningAmount) -> dict[str, object]:
    return RunOpeningAmountRead.model_validate(row, from_attributes=True).model_dump(mode="json")


def _declare(
    db: Session,
    context: CommandContext,
    runs: Sequence[Run],
    declaration: RunOpeningAmountDeclare,
) -> dict[UUID, int]:
    if db.get(Species, declaration.species) is None:
        raise Refusal(
            RefusalKind.INVALID, OPENING_AMOUNT_SPECIES_UNKNOWN, species=declaration.species
        )
    _require_unarchived(runs)
    rows = _species_declarations(db, context.workspace_id, runs, declaration.species)
    existing = {row.run_id: row for row in rows}
    declared_at = transaction_now(db)
    changed = []
    for run in runs:
        row = existing.get(run.id)
        if row is not None and row.reason == declaration.reason:
            continue
        before = None
        if row is None:
            row = RunOpeningAmount(
                id=uuid4(),
                workspace_id=context.workspace_id,
                run_id=run.id,
                species=declaration.species,
            )
            db.add(row)
        else:
            before = _evidence(row)
        row.reason = declaration.reason
        row.principal_id = context.actor.id
        row.actor_name = context.audit.actor_name
        row.declared_at = declared_at
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id=str(run.id),
            before=before,
            after=_evidence(row),
            workspace_id=context.workspace_id,
        )
        changed.append(run.id)
    revisions = bump_run_data_revisions(db, workspace_id=context.workspace_id, run_ids=changed)
    return {revision.run_id: revision.data_revision for revision in revisions}


def _remove(
    db: Session, context: CommandContext, runs: Sequence[Run], species: str
) -> dict[UUID, int]:
    rows = _species_declarations(db, context.workspace_id, runs, species)
    if not rows:
        raise workspace_not_found()
    _require_unarchived(runs)
    for row in rows:
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.DELETE,
            target_type=TargetType.RUN,
            target_id=str(row.run_id),
            before=_evidence(row),
            workspace_id=context.workspace_id,
        )
        db.delete(row)
    revisions = bump_run_data_revisions(
        db, workspace_id=context.workspace_id, run_ids=[row.run_id for row in rows]
    )
    return {revision.run_id: revision.data_revision for revision in revisions}


def declare_run_opening_amount(
    db: Session, context: CommandContext, run_id: UUID, declaration: RunOpeningAmountDeclare
) -> CommandResult:
    """Declare zero for one run and return its current data revision."""
    run = locked_run(db, context, run_id)
    revisions = _declare(db, context, [run], declaration)
    return CommandResult(200, "run", run.id, revisions.get(run.id, run.data_revision), None)


def remove_run_opening_amount(
    db: Session, context: CommandContext, run_id: UUID, species: str
) -> CommandResult:
    """Remove one species' declaration and return the run's new data revision."""
    run = locked_run(db, context, run_id)
    revisions = _remove(db, context, [run], species)
    return CommandResult(200, "run", run.id, revisions[run.id], None)


def _locked_experiment_runs(db: Session, workspace_id: UUID, experiment_id: UUID) -> Sequence[Run]:
    return db.scalars(
        select(Run)
        .where(Run.experiment_id == experiment_id, Run.workspace_id == workspace_id)
        .order_by(Run.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()


def declare_experiment_opening_amount(
    db: Session, context: CommandContext, experiment_id: UUID, declaration: RunOpeningAmountDeclare
) -> CommandResult:
    """Declare zero across the experiment's owned runs in one command."""
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    runs = _locked_experiment_runs(db, context.workspace_id, experiment.id)
    _declare(db, context, runs, declaration)
    return experiment_command_result(experiment)


def remove_experiment_opening_amount(
    db: Session, context: CommandContext, experiment_id: UUID, species: str
) -> CommandResult:
    """Remove one species' declarations across the experiment's owned runs."""
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    runs = _locked_experiment_runs(db, context.workspace_id, experiment.id)
    _remove(db, context, runs, species)
    return experiment_command_result(experiment)
