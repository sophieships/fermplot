"""Atomic home execution binding with retained planned units and interval evidence."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.models.domain import (
    Experiment,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    ExperimentUnitBinding,
    Run,
)
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiment_design import UNIT_FIELDS, _batch_error, _capacity, _json_value
from app.services.experiments import (
    assert_experiment_editable,
    record_experiment_change,
    visible_experiment,
)


def _visible_runs(db: Session, workspace_id: UUID, run_ids: set[str], *, lock=False):
    query = db.query(Run).filter(Run.workspace_id == workspace_id, Run.id.in_(run_ids))
    if lock:
        query = query.order_by(Run.id).with_for_update()
    rows = query.populate_existing().all()
    if len(rows) != len(run_ids):
        raise workspace_not_found("Run not found")
    return {str(row.id): row for row in rows}


def check_binding_visibility(
    db: Session, workspace_id: UUID, experiment_id: UUID, bindings: list[dict]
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
        raise workspace_not_found("Design unit not found")


def _binding_conflict(pointer: str, code: str) -> None:
    raise HTTPException(
        409, detail={"code": code, "errors": [{"pointer": pointer, "code": code}], "error_total": 1}
    )


def _publish_binding_change(
    db: Session,
    context: CommandContext,
    experiment: Experiment,
    before: dict,
    after: dict,
    change_id: UUID,
    *,
    reason: str | None = None,
) -> CommandResult:
    if after:
        experiment.record_revision += 1
        experiment.context_revision += 1
        db.flush()
        record_experiment_change(
            db, context, experiment, before, after, change_id=change_id, reason=reason
        )
    return CommandResult(
        200,
        "experiment",
        experiment.id,
        experiment.record_revision,
        experiment.context_revision,
        experiment.id,
    )


def bind_executions(db: Session, context: CommandContext, experiment_id: UUID) -> CommandResult:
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
        raise HTTPException(409, detail={"code": "reference_home_overlap"})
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
        raise workspace_not_found("Design unit not found")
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
    new_homes = 0
    for index, item in enumerate(items):
        run = runs[item["run_id"]]
        unit = units_by_id.get(item.get("unit_id"))
        current_unit = bound_runs.get(str(run.id))
        if current_unit is not None:
            if unit is current_unit:
                continue
            _binding_conflict(f"/bindings/{index}/run_id", "run_already_bound")
        if run.status == "archived":
            _binding_conflict(f"/bindings/{index}/run_id", "run_archived")
        if unit is not None:
            if unit.retired_at is not None:
                _binding_conflict(f"/bindings/{index}/unit_id", "unit_retired")
            if unit.current_run_id is not None:
                _binding_conflict(f"/bindings/{index}/unit_id", "unit_bound")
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
        new_homes += run.experiment_id is None
        changes.append((run, unit))
    _capacity(db, ExperimentDesignUnit, experiment, len(new_units), 0, 500)
    current_home_count = (
        db.query(func.count(Run.id))
        .filter(
            Run.workspace_id == context.workspace_id,
            Run.experiment_id == experiment_id,
            Run.status != "archived",
        )
        .scalar()
    )
    if new_homes and current_home_count + new_homes > 500:
        raise HTTPException(409, detail={"code": "experiment_capacity_exceeded", "limit": 500})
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
    before, after = {}, {}
    change_id = uuid4()
    now = datetime.now(timezone.utc)
    for run, _ in changes:
        before[str(run.id)] = {
            "experiment_id": _json_value(run.experiment_id),
            "unit_id": None,
            "binding_id": None,
        }
        run.experiment_id = experiment_id
    db.flush()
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
    before_snapshot = {"bindings": before}
    after_snapshot = {"bindings": after} if after else {}
    if new_units:
        before_snapshot["units"] = {str(row.id): None for row in new_units}
        after_snapshot["units"] = {
            str(row.id): {field: _json_value(getattr(row, field)) for field in UNIT_FIELDS}
            for row in new_units
        }
    if changes and experiment.status == "planned":
        before_snapshot["status"] = "planned"
        experiment.status = "active"
        after_snapshot["status"] = "active"
        if experiment.started_at is None:
            before_snapshot["started_at"] = None
            experiment.started_at = now
            after_snapshot["started_at"] = now.isoformat()
    return _publish_binding_change(
        db, context, experiment, before_snapshot, after_snapshot, change_id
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
        raise HTTPException(409, detail={"code": "run_home_conflict"})
    change_id = uuid4()
    if run.experiment_id is None:
        return _publish_binding_change(db, context, experiment, {}, {}, change_id)
    if run.status in {"running", "archived"}:
        raise HTTPException(409, detail={"code": "run_not_assignable"})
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
        interval.unbound_at = datetime.now(timezone.utc)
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
    return _publish_binding_change(
        db, context, experiment, before, after, change_id, reason=context.request.body["reason"]
    )
