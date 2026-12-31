"""Atomic home execution binding with retained planned units and interval evidence."""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import NamedTuple, NotRequired, TypedDict
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth import workspace_not_found
from app.core.clock import database_now
from app.core.run_status import ARCHIVED_RUN_STATUS, RunStatus
from app.core.study_limits import PLANNING_LIMITS
from app.kernel.refusals import BatchRefusal, Refusal, RefusalKind
from app.models.domain import (
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    ExperimentUnitBinding,
    Run,
)
from app.models.effects_captures import ExperimentConfirmation
from app.services.analysis_plans import CaptureControl, ensure_analysis_plan
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiment_conditions import carry_recorded_conditions, stage_conditions
from app.services.experiment_design import UNIT_FIELDS, _batch_error, _capacity, _json_value
from app.services.experiment_lifecycle import apply_transition, transition_allowed
from app.services.experiments import (
    assert_experiment_editable,
    publish_experiment_change,
    visible_experiment,
)
from app.services.response_spec_versions import latest_spec_versions
from app.services.run_status_moves import has_curated_generation


def _visible_runs(
    db: Session, workspace_id: UUID, run_ids: set[str], *, lock: bool = False
) -> dict[str, Run]:
    query = db.query(Run).filter(Run.workspace_id == workspace_id, Run.id.in_(run_ids))
    if lock:
        query = query.order_by(Run.id).with_for_update()
    rows = query.populate_existing().all()
    if len(rows) != len(run_ids):
        raise workspace_not_found()
    return {str(row.id): row for row in rows}


class _BindingReferences(TypedDict):
    run_id: str
    unit_id: NotRequired[str | None]


def check_binding_visibility(
    db: Session, workspace_id: UUID, experiment_id: UUID, bindings: Sequence[_BindingReferences]
) -> None:
    """Hide unknown or foreign runs and destinations before role checks and replay."""
    visible_experiment(db, workspace_id, experiment_id)
    _visible_runs(db, workspace_id, {item["run_id"] for item in bindings})
    unit_ids = {item["unit_id"] for item in bindings if item.get("unit_id") is not None}
    visible_count = (
        db.query(func.count(ExperimentDesignUnit.id))
        .filter(
            ExperimentDesignUnit.workspace_id == workspace_id,
            ExperimentDesignUnit.experiment_id == experiment_id,
            ExperimentDesignUnit.id.in_(unit_ids),
        )
        .scalar()
    )
    if visible_count != len(unit_ids):
        raise workspace_not_found()


def _binding_conflict(pointer: str, code: str) -> None:
    raise BatchRefusal(
        code, [{"pointer": pointer, "code": code}], error_total=1, kind=RefusalKind.CONFLICT
    )


class ConfirmationBinding(NamedTuple):
    created_at: datetime
    refusal: str | None


def confirmation_bindings(
    db: Session, workspace_id: UUID, unit_ids: Collection[UUID]
) -> dict[UUID, ConfirmationBinding]:
    """Include past bindings so a withdrawn run cannot reopen a prospective check."""
    row, binding = ExperimentConfirmation, ExperimentUnitBinding
    if not unit_ids:
        return {}
    response, spec = ExperimentResponseDefinition, ExperimentResponseSpecVersion
    current = (
        latest_spec_versions()
        .join(response, response.id == spec.response_id)
        .where(spec.response_id == row.response_id, response.retired_at.is_(None))
        .with_only_columns(spec.id)
        .correlate(row)
        .scalar_subquery()
    )
    committed = db.execute(
        select(
            row.unit_id,
            ExperimentDesignUnit.created_at,
            select(binding.id).where(binding.unit_id == row.unit_id).exists(),
            row.spec_version_id == current,
        )
        .join(ExperimentDesignUnit, ExperimentDesignUnit.id == row.unit_id)
        .where(row.workspace_id == workspace_id, row.unit_id.in_(unit_ids))
    )
    checks = {}
    for identity, created, used, matches in committed:
        reason = None
        if used:
            reason = "confirmation_already_bound"
        elif not matches:
            reason = "confirmation_response_changed"
        checks[identity] = ConfirmationBinding(created, reason)
    return checks


def check_confirmation_bindings(
    db: Session,
    workspace_id: UUID,
    destinations: dict[UUID, tuple[Run, str]],
) -> None:
    """Admit a fresh run once, before any result, under the experiment and run locks."""
    binding = ExperimentUnitBinding
    for unit_id, check in confirmation_bindings(db, workspace_id, destinations).items():
        run, pointer = destinations[unit_id]
        if check.refusal is not None:
            _binding_conflict(f"{pointer}/unit_id", check.refusal)
        if (
            run.status != RunStatus.DRAFT
            or run.created_at <= check.created_at
            or has_curated_generation(db, run.id)
            or db.scalar(select(binding.id).where(binding.run_id == run.id))
            or db.scalar(
                select(ExperimentResponseResult.run_id).where(
                    ExperimentResponseResult.run_id == run.id
                )
            )
        ):
            _binding_conflict(f"{pointer}/run_id", "confirmation_requires_fresh_run")


def bind_executions(
    db: Session, context: CommandContext, experiment_id: UUID, capture: CaptureControl | None = None
) -> CommandResult:
    """Bind existing executions to explicit slots and activate a planned study once."""
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    assert_experiment_editable(experiment, context.request.precondition)
    items = context.request.body["bindings"]
    run_ids = {item["run_id"] for item in items}
    unit_ids = [item["unit_id"] for item in items if item.get("unit_id") is not None]
    if len(run_ids) != len(items):
        _batch_error("/bindings", "duplicate_run")
    if len(unit_ids) != len(set(unit_ids)):
        _batch_error("/bindings", "duplicate_unit")
    runs = _visible_runs(db, context.workspace_id, run_ids, lock=True)
    for index, item in enumerate(items):
        if runs[item["run_id"]].experiment_id not in {None, experiment_id}:
            _binding_conflict(f"/bindings/{index}/run_id", "run_home_conflict")
    if (
        db.query(ExperimentReferenceRun.id)
        .filter(
            ExperimentReferenceRun.workspace_id == context.workspace_id,
            ExperimentReferenceRun.experiment_id == experiment_id,
            ExperimentReferenceRun.run_id.in_(run_ids),
            ExperimentReferenceRun.removed_at.is_(None),
        )
        .first()
        is not None
    ):
        raise Refusal(RefusalKind.CONFLICT, "reference_home_overlap")
    units = (
        db.query(ExperimentDesignUnit)
        .filter(
            ExperimentDesignUnit.workspace_id == context.workspace_id,
            ExperimentDesignUnit.experiment_id == experiment_id,
            or_(
                ExperimentDesignUnit.id.in_(unit_ids),
                ExperimentDesignUnit.current_run_id.in_(run_ids),
            ),
        )
        .order_by(ExperimentDesignUnit.id)
        .populate_existing()
        .with_for_update()
        .all()
    )
    units_by_id = {str(row.id): row for row in units}
    if any(identifier not in units_by_id for identifier in unit_ids):
        raise workspace_not_found()
    bound_runs = {str(row.current_run_id): row for row in units if row.current_run_id is not None}
    next_position = (
        db.query(func.max(ExperimentDesignUnit.position))
        .filter(
            ExperimentDesignUnit.workspace_id == context.workspace_id,
            ExperimentDesignUnit.experiment_id == experiment_id,
        )
        .scalar()
        or 0
    ) + 1
    changes = []
    new_units = []
    planned = []
    new_homes = 0
    destinations = {}
    for index, item in enumerate(items):
        run = runs[item["run_id"]]
        unit = units_by_id.get(item.get("unit_id"))
        current_unit = bound_runs.get(str(run.id))
        if current_unit is not None:
            if unit is current_unit:
                continue
            _binding_conflict(f"/bindings/{index}/run_id", "run_already_bound")
        if run.status == ARCHIVED_RUN_STATUS:
            _binding_conflict(f"/bindings/{index}/run_id", "run_archived")
        if unit is not None:
            if unit.retired_at is not None:
                _binding_conflict(f"/bindings/{index}/unit_id", "unit_retired")
            if unit.current_run_id is not None:
                _binding_conflict(f"/bindings/{index}/unit_id", "unit_bound")
            destinations[unit.id] = (run, f"/bindings/{index}")
        else:
            content = dict(item["unit"])
            position = content.pop("position", None)
            if position is None:
                if next_position > 2147483647:
                    _batch_error(f"/bindings/{index}/unit/position", "position_required")
                position = next_position
            next_position = max(next_position, position + 1)
            unit = ExperimentDesignUnit(
                id=uuid4(),
                workspace_id=context.workspace_id,
                experiment_id=experiment_id,
                position=position,
                **content,
            )
            new_units.append(unit)
            planned.extend({**value, "unit_id": str(unit.id)} for value in item.get("planned", ()))
        new_homes += run.experiment_id is None
        changes.append((run, unit))
    _capacity(
        db, ExperimentDesignUnit, experiment, len(new_units), 0, PLANNING_LIMITS["planned_units"]
    )
    check_confirmation_bindings(db, context.workspace_id, destinations)
    current_home_count = (
        db.query(func.count(Run.id))
        .filter(
            Run.workspace_id == context.workspace_id,
            Run.experiment_id == experiment_id,
            Run.status != ARCHIVED_RUN_STATUS,
        )
        .scalar()
    )
    limit = PLANNING_LIMITS["home_runs"]
    if new_homes and current_home_count + new_homes > limit:
        raise Refusal(RefusalKind.CONFLICT, "experiment_capacity_exceeded", limit=limit)
    placements = [row.placement for row in new_units if row.placement is not None]
    if len(placements) != len(set(placements)):
        _batch_error("/bindings", "duplicate_placement")
    if (
        placements
        and db.query(ExperimentDesignUnit.id)
        .filter(
            ExperimentDesignUnit.workspace_id == context.workspace_id,
            ExperimentDesignUnit.experiment_id == experiment_id,
            ExperimentDesignUnit.retired_at.is_(None),
            ExperimentDesignUnit.placement.in_(placements),
        )
        .first()
        is not None
    ):
        _batch_error("/bindings", "duplicate_placement")
    control = capture(experiment) if capture else None
    before, after = {}, {}
    change_id = uuid4()
    now = database_now(db)
    for run, _ in changes:
        before[str(run.id)] = {
            "experiment_id": _json_value(run.experiment_id),
            "unit_id": None,
            "binding_id": None,
        }
        run.experiment_id = experiment_id
    db.flush()
    new_bindings = []
    for run, unit in changes:
        interval = ExperimentUnitBinding(
            id=uuid4(),
            workspace_id=context.workspace_id,
            experiment_id=experiment_id,
            unit_id=unit.id,
            run_id=run.id,
            bound_at=now,
            bound_change_id=change_id,
        )
        after[str(run.id)] = {
            "experiment_id": str(experiment_id),
            "unit_id": str(unit.id),
            "binding_id": str(interval.id),
        }
        unit.current_run_id = run.id
        db.add_all([unit, interval])
        new_bindings.append(interval)
    for (_, run_id), carried in carry_recorded_conditions(
        db, context.workspace_id, new_bindings
    ).items():
        after[str(run_id)]["carried_assignments"] = carried
    before_snapshot: dict[str, object] = {"bindings": before}
    after_snapshot: dict[str, object] = {"bindings": after} if after else {}
    if new_units:
        before_snapshot["units"] = {str(row.id): None for row in new_units}
        after_snapshot["units"] = {
            str(row.id): {field: _json_value(getattr(row, field)) for field in UNIT_FIELDS}
            for row in new_units
        }
    if planned:
        db.flush()
        prior, assigned = stage_conditions(
            db, context, experiment, change_id, planned, lambda _: None
        )
        before_snapshot["assignments"] = prior
        after_snapshot["assignments"] = assigned
    if changes and transition_allowed(experiment, "start"):
        started_before, started_after = apply_transition(db, experiment, {"action": "start"})
        before_snapshot.update(started_before)
        after_snapshot.update(started_after)
    if after_snapshot:
        ensure_analysis_plan(
            db, experiment, context.request.operation, change_id=change_id, control_change=control
        )
    return publish_experiment_change(
        db, context, experiment, before_snapshot, after_snapshot, change_id=change_id
    )


def unassign_execution(
    db: Session,
    context: CommandContext,
    experiment_id: UUID,
    run_id: UUID,
) -> CommandResult:
    """Clear a stopped execution's home while preserving its slot and all scientific rows."""
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    assert_experiment_editable(experiment, context.request.precondition)
    run = _visible_runs(db, context.workspace_id, {str(run_id)}, lock=True)[str(run_id)]
    if run.experiment_id not in {None, experiment_id}:
        raise Refusal(RefusalKind.CONFLICT, "run_home_conflict")
    change_id = uuid4()
    if run.experiment_id is None:
        return publish_experiment_change(db, context, experiment, {}, {}, change_id=change_id)
    if run.status in {RunStatus.RUNNING, ARCHIVED_RUN_STATUS}:
        raise Refusal(RefusalKind.CONFLICT, "run_not_assignable")
    unit = (
        db.query(ExperimentDesignUnit)
        .filter(
            ExperimentDesignUnit.workspace_id == context.workspace_id,
            ExperimentDesignUnit.experiment_id == experiment_id,
            ExperimentDesignUnit.current_run_id == run_id,
        )
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    interval = None
    if unit is not None:
        interval = (
            db.query(ExperimentUnitBinding)
            .filter(
                ExperimentUnitBinding.workspace_id == context.workspace_id,
                ExperimentUnitBinding.experiment_id == experiment_id,
                ExperimentUnitBinding.unit_id == unit.id,
                ExperimentUnitBinding.run_id == run_id,
                ExperimentUnitBinding.unbound_at.is_(None),
            )
            .with_for_update()
            .one()
        )
        unit.current_run_id = None
        interval.unbound_at = database_now(db)
        interval.unbound_change_id = change_id
        db.flush()
    run.experiment_id = None
    before = {
        "bindings": {
            str(run_id): {
                "experiment_id": str(experiment_id),
                "unit_id": str(unit.id) if unit is not None else None,
                "binding_id": str(interval.id) if interval is not None else None,
            }
        }
    }
    after = {
        "bindings": {str(run_id): {"experiment_id": None, "unit_id": None, "binding_id": None}}
    }
    return publish_experiment_change(
        db,
        context,
        experiment,
        before,
        after,
        change_id=change_id,
        reason=context.request.body["reason"],
    )
