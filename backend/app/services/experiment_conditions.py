"""Read and edit planned and binding-scoped recorded factor assignments."""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import ColumnElement, and_, or_, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.digests import ASCII_SPACED, canonical_bytes
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    ConditionAssignment,
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    ExperimentUnitBinding,
    FactorDefinition,
)
from app.services.analysis_plans import CaptureControl, ensure_analysis_plan
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiment_design import (
    _batch_error,
    _json_value,
    _latest_version,
    _locked_experiment,
    _visible_rows,
    check_confirmation_edits,
)
from app.services.experiments import publish_experiment_change


def _condition_snapshot(row: ConditionAssignment) -> dict[str, JsonValue]:
    return {
        field: _json_value(getattr(row, field))
        for field in (
            "id",
            "unit_id",
            "binding_id",
            "factor_id",
            "factor_version_id",
            "kind",
            "value_numeric",
            "value_categorical",
            "provenance",
            "reason",
        )
    }


def current_condition_assignment() -> ColumnElement[bool]:
    """Select unsuperseded planned values and recorded values of the open binding."""
    return and_(
        ConditionAssignment.superseded_at.is_(None),
        or_(
            ConditionAssignment.binding_id.is_(None),
            select(ExperimentUnitBinding.id)
            .where(
                ExperimentUnitBinding.id == ConditionAssignment.binding_id,
                ExperimentUnitBinding.unbound_at.is_(None),
            )
            .exists(),
        ),
    )


def carry_recorded_conditions(
    db: Session, workspace_id: UUID, new_bindings: Sequence[ExperimentUnitBinding]
) -> dict[tuple[UUID, UUID], dict[str, str]]:
    """Copy a run's current recorded values from its latest closed binding in the experiment."""
    if not new_bindings:
        return {}
    destinations = {(binding.experiment_id, binding.run_id): binding for binding in new_bindings}
    binding = ExperimentUnitBinding
    latest = (
        select(binding.id, binding.experiment_id, binding.run_id)
        .outerjoin(ExperimentChange, ExperimentChange.id == binding.unbound_change_id)
        .where(
            binding.workspace_id == workspace_id,
            binding.unbound_at.is_not(None),
            tuple_(binding.experiment_id, binding.run_id).in_(destinations),
        )
        .ext(distinct_on(binding.experiment_id, binding.run_id))
        # A move's pending close change is newer than any published revision.
        .order_by(
            binding.experiment_id,
            binding.run_id,
            ExperimentChange.record_revision.desc().nulls_first(),
        )
        .subquery()
    )
    sources = db.execute(
        select(ConditionAssignment, latest.c.run_id)
        .join(latest, latest.c.id == ConditionAssignment.binding_id)
        .where(ConditionAssignment.superseded_at.is_(None))
    )
    carried = {}
    for source, run_id in sources:
        destination = destinations[source.experiment_id, run_id]
        assert destination.bound_change_id is not None
        assignment = ConditionAssignment(
            id=uuid4(),
            workspace_id=workspace_id,
            experiment_id=source.experiment_id,
            unit_id=destination.unit_id,
            binding_id=destination.id,
            factor_id=source.factor_id,
            factor_version_id=source.factor_version_id,
            kind=source.kind,
            value_numeric=source.value_numeric,
            value_categorical=source.value_categorical,
            provenance=source.provenance,
            reason=source.reason,
            actor_name=source.actor_name,
            actor_principal_id=source.actor_principal_id,
            change_id=destination.bound_change_id,
        )
        db.add(assignment)
        carried.setdefault((destination.experiment_id, run_id), {})[str(assignment.id)] = str(
            source.id
        )
    return carried


def edit_conditions(
    db: Session, context: CommandContext, experiment_id: UUID, capture: CaptureControl
) -> CommandResult:
    """Supersede planned or recorded assignments, retaining pinned versions and provenance."""
    experiment = _locked_experiment(db, context, experiment_id)
    change_id = uuid4()
    before, after = stage_conditions(
        db, context, experiment, change_id, context.request.body["assignments"], capture
    )
    return publish_experiment_change(
        db,
        context,
        experiment,
        {"assignments": before},
        {"assignments": after} if after else {},
        change_id=change_id,
    )


def stage_conditions(
    db: Session,
    context: CommandContext,
    experiment: Experiment,
    change_id: UUID,
    items: Sequence[Mapping[str, Any]],
    capture: CaptureControl,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply assignments within an edit that publishes the experiment change."""
    experiment_id = experiment.id
    keys = [(item["unit_id"], item["factor_id"], item["kind"]) for item in items]
    if len(keys) != len(set(keys)):
        _batch_error("/assignments", "duplicate_cell")
    recorded_units = {unit_id for unit_id, _, kind in keys if kind == "recorded"}
    bindings = {}
    if recorded_units:
        bindings = {
            str(unit_id): binding_id
            for unit_id, binding_id in db.execute(
                select(ExperimentUnitBinding.unit_id, ExperimentUnitBinding.id).where(
                    ExperimentUnitBinding.workspace_id == context.workspace_id,
                    ExperimentUnitBinding.experiment_id == experiment_id,
                    ExperimentUnitBinding.unit_id.in_(recorded_units),
                    ExperimentUnitBinding.unbound_at.is_(None),
                )
            )
        }
    units = _visible_rows(
        db,
        ExperimentDesignUnit,
        context.workspace_id,
        experiment_id,
        {item["unit_id"] for item in items},
    )
    factors = _visible_rows(
        db,
        FactorDefinition,
        context.workspace_id,
        experiment_id,
        {item["factor_id"] for item in items},
    )
    versions = {identifier: _latest_version(db, row.id) for identifier, row in factors.items()}
    current = {}
    snapshot_bytes = 0
    selected = (
        db.query(ConditionAssignment)
        .filter(
            ConditionAssignment.workspace_id == context.workspace_id,
            ConditionAssignment.experiment_id == experiment_id,
            tuple_(
                ConditionAssignment.unit_id, ConditionAssignment.factor_id, ConditionAssignment.kind
            ).in_(keys),
            current_condition_assignment(),
        )
        .limit(10000)
    )
    for row in selected:
        key = (str(row.unit_id), str(row.factor_id), row.kind)
        snapshot_bytes += len(canonical_bytes(_condition_snapshot(row), ASCII_SPACED))
        if snapshot_bytes > 8 * 1024 * 1024:
            raise Refusal(RefusalKind.TOO_LARGE, "context_snapshot_too_large")
        current[key] = row
    before, after, changes = {}, {}, []
    now = utc_now()
    for index, (key, item) in enumerate(zip(keys, items, strict=True)):
        binding_id = None
        if key[2] == "recorded":
            binding_id = bindings.get(key[0])
            if binding_id is None:
                _batch_error(
                    f"/assignments/{index}/unit_id",
                    "recorded_condition_requires_binding",
                    kind=RefusalKind.CONFLICT,
                )
        row = current.get(key)
        cell = ":".join(key)
        if item.get("clear"):
            if row is not None:
                before[cell] = _condition_snapshot(row)
                changes.append((row, None))
                after[cell] = {
                    "unit_id": key[0],
                    "binding_id": _json_value(binding_id),
                    "factor_id": key[1],
                    "kind": key[2],
                    "clear": True,
                    "reason": item.get("reason"),
                }
            continue
        unit, factor, version = units[key[0]], factors[key[1]], versions[key[1]]
        if unit.retired_at is not None or factor.retired_at is not None:
            _batch_error(f"/assignments/{index}", "design_item_retired", kind=RefusalKind.CONFLICT)
        value_numeric = (
            Decimal(item["value_numeric"]) if item.get("value_numeric") is not None else None
        )
        value_categorical = item.get("value_categorical")
        if version.kind == "numeric" and value_numeric is None:
            _batch_error(f"/assignments/{index}/value_numeric", "numeric_value_required")
        if version.kind == "categorical" and value_categorical not in (version.levels or ()):
            _batch_error(f"/assignments/{index}/value_categorical", "undeclared_level")
        content = dict(
            factor_version_id=version.id,
            value_numeric=value_numeric,
            value_categorical=value_categorical,
            provenance=item.get("provenance"),
            reason=item.get("reason"),
        )
        if row is not None and all(
            getattr(row, field) == value for field, value in content.items()
        ):
            continue
        if row is not None and row.kind == "recorded" and item.get("reason") is None:
            _batch_error(f"/assignments/{index}/reason", "correction_reason_required")
        before[cell] = _condition_snapshot(row) if row is not None else None
        replacement = ConditionAssignment(
            id=uuid4(),
            workspace_id=context.workspace_id,
            experiment_id=experiment_id,
            unit_id=unit.id,
            binding_id=binding_id,
            factor_id=factor.id,
            kind=key[2],
            actor_name=context.audit.actor_name,
            actor_principal_id=context.actor.id,
            change_id=change_id,
            **content,
        )
        changes.append((row, replacement))
        after[cell] = _condition_snapshot(replacement)
    check_confirmation_edits(
        db,
        experiment,
        {item["unit_id"] for item in after.values() if item["kind"] == "planned"},
        "/assignments",
    )
    control = capture(experiment) if changes else None
    for row, _ in changes:
        if row is not None:
            row.superseded_at = now
            row.superseded_by_change_id = change_id
    db.flush()
    for _, replacement in changes:
        if replacement is not None:
            db.add(replacement)
    if after:
        ensure_analysis_plan(
            db, experiment, context.request.operation, change_id=change_id, control_change=control
        )
    return before, after
