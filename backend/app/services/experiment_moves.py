"""Atomic reasoned moves retaining every source plan and binding interval."""

from collections.abc import Mapping, Sequence
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import func, or_, tuple_
from sqlalchemy.orm import Session

from app.auth import workspace_not_found
from app.core.clock import database_now
from app.core.run_status import ARCHIVED_RUN_STATUS, RunStatus
from app.core.study_limits import PLANNING_LIMITS
from app.kernel.refusals import PreconditionRequiredError, Refusal, RefusalKind
from app.kernel.wire import versioned_etag
from app.models.domain import (
    Experiment,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    ExperimentUnitBinding,
    Run,
)
from app.services.analysis_plans import CaptureControl, ensure_analysis_plan
from app.services.command_receipts import CommandContext, CommandResult, ExperimentResultReference
from app.services.experiment_conditions import carry_recorded_conditions
from app.services.experiment_design import UNIT_FIELDS, _batch_error, _json_value
from app.services.experiment_lifecycle import apply_transition, transition_allowed
from app.services.experiment_membership import (
    _binding_conflict,
    _visible_runs,
    check_confirmation_bindings,
)
from app.services.experiments import assert_experiment_state_editable, record_experiment_change


def _parent_ids(moves: Sequence[Mapping[str, str | None]]) -> set[str]:
    return {
        identifier
        for item in moves
        for identifier in (item["experiment_id"], item["expected_home_experiment_id"])
        if identifier is not None
    }


def check_move_visibility(db: Session, workspace_id: UUID, body: Mapping[str, Any]) -> None:
    """Scope every supplied parent, execution and explicit destination before replay."""
    parent_ids = _parent_ids(body["moves"]) | set(body.get("expected_revisions") or {})
    visible = (
        db.query(func.count(Experiment.id))
        .filter(Experiment.workspace_id == workspace_id, Experiment.id.in_(parent_ids))
        .scalar()
    )
    if visible != len(parent_ids):
        raise workspace_not_found()
    _visible_runs(db, workspace_id, {item["run_id"] for item in body["moves"]})
    destinations = {
        (item["unit_id"], item["experiment_id"])
        for item in body["moves"]
        if item.get("unit_id") is not None
    }
    count = (
        db.query(func.count(ExperimentDesignUnit.id))
        .filter(
            ExperimentDesignUnit.workspace_id == workspace_id,
            tuple_(ExperimentDesignUnit.id, ExperimentDesignUnit.experiment_id).in_(destinations),
        )
        .scalar()
    )
    if count != len(destinations):
        raise workspace_not_found()


def _lock_parents(db: Session, context: CommandContext) -> dict[str, Experiment]:
    body = context.request.body
    expected = body.get("expected_revisions")
    if expected is None:
        raise PreconditionRequiredError()
    parent_ids = _parent_ids(body["moves"])
    if set(expected) != parent_ids:
        _batch_error("/expected_revisions", "expected_parent_set_mismatch")
    parents = (
        db.query(Experiment)
        .filter(Experiment.workspace_id == context.workspace_id, Experiment.id.in_(parent_ids))
        .order_by(Experiment.id)
        .populate_existing()
        .with_for_update()
        .all()
    )
    if len(parents) != len(parent_ids):
        raise workspace_not_found()
    stale = [
        {
            "id": str(row.id),
            "current_record_revision": str(row.record_revision),
            "etag": versioned_etag("experiment", row.id, row.record_revision),
        }
        for row in parents
        if expected[str(row.id)] != str(row.record_revision)
    ]
    if stale:
        raise Refusal(
            RefusalKind.PRECONDITION_FAILED,
            "precondition_failed",
            conflicts=stale[:100],
            conflict_total=len(stale),
        )
    for row in parents:
        assert_experiment_state_editable(row)
    return {str(row.id): row for row in parents}


def move_executions(db: Session, context: CommandContext, capture: CaptureControl) -> CommandResult:
    """Move all stopped runs together after locking every parent in UUID order."""
    parents = _lock_parents(db, context)
    items = context.request.body["moves"]
    run_ids = {item["run_id"] for item in items}
    unit_ids = [item["unit_id"] for item in items if item.get("unit_id") is not None]
    if len(run_ids) != len(items):
        _batch_error("/moves", "duplicate_run")
    if len(unit_ids) != len(set(unit_ids)):
        _batch_error("/moves", "duplicate_unit")
    runs = _visible_runs(db, context.workspace_id, run_ids, lock=True)
    for index, item in enumerate(items):
        run = runs[item["run_id"]]
        if _json_value(run.experiment_id) != item["expected_home_experiment_id"]:
            _binding_conflict(f"/moves/{index}/expected_home_experiment_id", "run_home_changed")
        if run.status in {RunStatus.RUNNING, ARCHIVED_RUN_STATUS}:
            _binding_conflict(f"/moves/{index}/run_id", "run_not_assignable")
    units = (
        db.query(ExperimentDesignUnit)
        .filter(
            ExperimentDesignUnit.workspace_id == context.workspace_id,
            ExperimentDesignUnit.experiment_id.in_(parents),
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
    by_id = {str(row.id): row for row in units}
    bound = {str(row.current_run_id): row for row in units if row.current_run_id is not None}
    if any(identifier not in by_id for identifier in unit_ids):
        raise workspace_not_found()
    intervals = (
        db.query(ExperimentUnitBinding)
        .filter(
            ExperimentUnitBinding.workspace_id == context.workspace_id,
            ExperimentUnitBinding.run_id.in_(run_ids),
            ExperimentUnitBinding.unbound_at.is_(None),
        )
        .order_by(ExperimentUnitBinding.id)
        .with_for_update()
        .all()
    )
    open_bindings = {str(row.run_id): row for row in intervals}
    references = (
        db.query(ExperimentReferenceRun)
        .filter(
            ExperimentReferenceRun.workspace_id == context.workspace_id,
            ExperimentReferenceRun.experiment_id.in_(parents),
            ExperimentReferenceRun.run_id.in_(run_ids),
            ExperimentReferenceRun.removed_at.is_(None),
        )
        .order_by(ExperimentReferenceRun.id)
        .with_for_update()
        .all()
    )
    reference_by_pair = {(str(row.experiment_id), str(row.run_id)): row for row in references}
    positions = dict(
        db.query(ExperimentDesignUnit.experiment_id, func.max(ExperimentDesignUnit.position))
        .filter(
            ExperimentDesignUnit.workspace_id == context.workspace_id,
            ExperimentDesignUnit.experiment_id.in_(parents),
        )
        .group_by(ExperimentDesignUnit.experiment_id)
        .all()
    )
    next_position = {key: (positions.get(row.id) or 0) + 1 for key, row in parents.items()}
    changes, new_units = [], []
    destinations = {}
    for index, item in enumerate(items):
        run = runs[item["run_id"]]
        destination = item["experiment_id"]
        unit = by_id.get(item.get("unit_id"))
        previous = bound.get(str(run.id))
        reference = reference_by_pair.get((destination, str(run.id)))
        if reference is not None and not item["acknowledge_reference_removal"]:
            _binding_conflict(
                f"/moves/{index}/acknowledge_reference_removal", "reference_removal_required"
            )
        if reference is None and item["acknowledge_reference_removal"]:
            _batch_error(
                f"/moves/{index}/acknowledge_reference_removal", "reference_removal_not_required"
            )
        if unit is previous and unit is not None:
            continue
        if unit is not None:
            if str(unit.experiment_id) != destination:
                raise workspace_not_found()
            if unit.retired_at is not None:
                _binding_conflict(f"/moves/{index}/unit_id", "unit_retired")
            destinations[unit.id] = (run, f"/moves/{index}")
        else:
            content = dict(item["unit"])
            position = content.pop("position", None)
            if position is None:
                position = next_position[destination]
            if position > 2147483647:
                _batch_error(f"/moves/{index}/unit/position", "position_required")
            next_position[destination] = max(next_position[destination], position + 1)
            unit = ExperimentDesignUnit(
                id=uuid4(),
                workspace_id=context.workspace_id,
                experiment_id=parents[destination].id,
                position=position,
                **content,
            )
            new_units.append(unit)
        changes.append((run, previous, unit, reference))
    moving = {str(run.id) for run, _, _, _ in changes}
    for _, _, destination, _ in changes:
        if destination.current_run_id is not None and str(destination.current_run_id) not in moving:
            _binding_conflict("/moves", "unit_bound")
    check_confirmation_bindings(db, context.workspace_id, destinations)
    _check_capacity(db, context.workspace_id, parents, changes, new_units)
    controls = {key: capture(parent) for key, parent in parents.items()}
    before: dict[str, dict[str, Any]] = {key: {"bindings": {}} for key in parents}
    after: dict[str, dict[str, Any]] = {key: {} for key in parents}
    change_ids = {key: uuid4() for key in parents}
    now = database_now(db)
    for run, previous, destination, reference in changes:
        source_id = cast(str | None, _json_value(run.experiment_id))
        destination_id = str(destination.experiment_id)
        old = open_bindings.get(str(run.id))
        old_value = {
            "experiment_id": source_id,
            "unit_id": str(previous.id) if previous else None,
            "binding_id": str(old.id) if old is not None else None,
        }
        for parent_id in cast(set[str], {source_id, destination_id} - {None}):
            before[parent_id]["bindings"][str(run.id)] = old_value
        if previous is not None:
            previous.current_run_id = None
            old = cast(ExperimentUnitBinding, old)
            old.unbound_at = now
            old.unbound_change_id = change_ids[cast(str, source_id)]
        if reference is not None:
            reference.removed_at = now
            reference.removed_change_id = change_ids[destination_id]
            before[destination_id].setdefault("references", {})[str(reference.id)] = {
                "removed_at": None
            }
            after[destination_id].setdefault("references", {})[str(reference.id)] = {
                "removed_at": now.isoformat()
            }
    db.flush()
    for run, _, destination, _ in changes:
        run.experiment_id = destination.experiment_id
    db.flush()
    new_bindings = []
    for run, previous, destination, _ in changes:
        destination_id = str(destination.experiment_id)
        source_id = (
            str(previous.experiment_id)
            if previous is not None
            else next(
                item["expected_home_experiment_id"]
                for item in items
                if item["run_id"] == str(run.id)
            )
        )
        interval = ExperimentUnitBinding(
            id=uuid4(),
            workspace_id=context.workspace_id,
            experiment_id=destination.experiment_id,
            unit_id=destination.id,
            run_id=run.id,
            bound_at=now,
            bound_change_id=change_ids[destination_id],
        )
        destination.current_run_id = run.id
        db.add_all([destination, interval])
        new_bindings.append(interval)
        value = {
            "experiment_id": destination_id,
            "unit_id": str(destination.id),
            "binding_id": str(interval.id),
        }
        for parent_id in {source_id, destination_id} - {None}:
            after[parent_id].setdefault("bindings", {})[str(run.id)] = value
        parent = parents[destination_id]
        if transition_allowed(parent, "start"):
            started_before, started_after = apply_transition(db, parent, {"action": "start"})
            before[destination_id].update(started_before)
            after[destination_id].update(started_after)
    for (experiment_id, run_id), carried in carry_recorded_conditions(
        db, context.workspace_id, new_bindings
    ).items():
        destination_bindings = after[str(experiment_id)]["bindings"]
        destination_bindings[str(run_id)] = {
            **destination_bindings[str(run_id)],
            "carried_assignments": carried,
        }
    for unit in new_units:
        parent_id = str(unit.experiment_id)
        before[parent_id].setdefault("units", {})[str(unit.id)] = None
        after[parent_id].setdefault("units", {})[str(unit.id)] = {
            field: _json_value(getattr(unit, field)) for field in UNIT_FIELDS
        }
    for parent_id, parent in parents.items():
        if after[parent_id]:
            ensure_analysis_plan(
                db,
                parent,
                context.request.operation,
                change_id=change_ids[parent_id],
                control_change=controls[parent_id],
            )
            parent.record_revision += 1
            parent.context_revision += 1
    db.flush()
    for parent_id, parent in parents.items():
        if after[parent_id]:
            record_experiment_change(
                db,
                context,
                parent,
                before[parent_id],
                after[parent_id],
                change_id=change_ids[parent_id],
                reason=context.request.body["reason"],
            )
    return CommandResult(
        200,
        "experiment_move",
        context.receipt_id,
        None,
        None,
        experiments=tuple(
            ExperimentResultReference(row.id, row.record_revision, row.context_revision)
            for row in parents.values()
        ),
    )


def _check_capacity(
    db: Session,
    workspace_id: UUID,
    parents: dict[str, Experiment],
    changes: list[
        tuple[Run, ExperimentDesignUnit | None, ExperimentDesignUnit, ExperimentReferenceRun | None]
    ],
    new_units: list[ExperimentDesignUnit],
) -> None:
    unit_counts = dict(
        db.query(ExperimentDesignUnit.experiment_id, func.count(ExperimentDesignUnit.id))
        .filter(
            ExperimentDesignUnit.workspace_id == workspace_id,
            ExperimentDesignUnit.experiment_id.in_(parents),
            ExperimentDesignUnit.retired_at.is_(None),
        )
        .group_by(ExperimentDesignUnit.experiment_id)
        .all()
    )
    home_counts = dict(
        db.query(Run.experiment_id, func.count(Run.id))
        .filter(
            Run.workspace_id == workspace_id,
            Run.experiment_id.in_(parents),
            Run.status != ARCHIVED_RUN_STATUS,
        )
        .group_by(Run.experiment_id)
        .all()
    )
    for parent in parents.values():
        added = sum(unit.experiment_id == parent.id for unit in new_units)
        net = sum(
            int(destination.experiment_id == parent.id) - int(run.experiment_id == parent.id)
            for run, _, destination, _ in changes
        )
        units, homes = PLANNING_LIMITS["planned_units"], PLANNING_LIMITS["home_runs"]
        for over, limit in (
            (added and unit_counts.get(parent.id, 0) + added > units, units),
            (net > 0 and home_counts.get(parent.id, 0) + net > homes, homes),
        ):
            if over:
                raise Refusal(RefusalKind.CONFLICT, "experiment_capacity_exceeded", limit=limit)
    placements = [
        (unit.experiment_id, unit.placement) for unit in new_units if unit.placement is not None
    ]
    if len(placements) != len(set(placements)):
        _batch_error("/moves", "duplicate_placement")
    if (
        placements
        and db.query(ExperimentDesignUnit.id)
        .filter(
            ExperimentDesignUnit.workspace_id == workspace_id,
            ExperimentDesignUnit.retired_at.is_(None),
            tuple_(ExperimentDesignUnit.experiment_id, ExperimentDesignUnit.placement).in_(
                placements
            ),
        )
        .first()
        is not None
    ):
        _batch_error("/moves", "duplicate_placement")
