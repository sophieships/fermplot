"""Atomic study design edits with stable identities and retained scientific context."""

import json
from decimal import Decimal
from typing import NoReturn, cast
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import JsonValue
from sqlalchemy import func, null, tuple_
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.core.clock import utc_now
from app.core.study_limits import PLANNING_LIMITS
from app.models.domain import (
    ConditionAssignment,
    Experiment,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    FactorDefinition,
    FactorDefinitionVersion,
    Unit,
)
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiments import (
    assert_delegated_draft,
    assert_experiment_editable,
    publish_experiment_change,
    visible_experiment,
)

UNIT_FIELDS = (
    "label",
    "position",
    "sample_role",
    "design_role",
    "replicate_kind",
    "block_label",
    "replicate_group",
    "placement",
    "note",
)
VERSION_FIELDS = ("name", "kind", "unit_id", "dimensionless", "levels")


def _json_value(value: object) -> JsonValue:
    return json.loads(json.dumps(value, default=str))


type _DesignRow = ExperimentDesignUnit | ExperimentResponseDefinition | FactorDefinition


def _visible_rows[T: _DesignRow](
    db: Session, model: type[T], workspace_id: UUID, experiment_id: UUID, ids: set[str]
) -> dict[str, T]:
    rows = (
        db.query(model)
        .filter(
            model.workspace_id == workspace_id,
            model.experiment_id == experiment_id,
            model.id.in_(ids),
        )
        .populate_existing()
        .all()
    )
    if len(rows) != len(ids):
        raise workspace_not_found()
    return {str(row.id): row for row in rows}


def check_design_visibility(
    db: Session, workspace_id: UUID, experiment_id: UUID, body: dict
) -> None:
    """Hide foreign or unknown child identities before role checks and replay."""
    visible_experiment(db, workspace_id, experiment_id)
    for key, model in (("units", ExperimentDesignUnit), ("factors", FactorDefinition)):
        if key in body:
            ids = {item["id"] for item in body[key] if item.get("id") is not None}
            _visible_rows(db, model, workspace_id, experiment_id, ids)
    if "assignments" in body:
        _visible_rows(
            db,
            ExperimentDesignUnit,
            workspace_id,
            experiment_id,
            {item["unit_id"] for item in body["assignments"]},
        )
        _visible_rows(
            db,
            FactorDefinition,
            workspace_id,
            experiment_id,
            {item["factor_id"] for item in body["assignments"]},
        )


def _batch_error(pointer: str, code: str, *, status: int = 422) -> NoReturn:
    raise HTTPException(
        status_code=status,
        detail={
            "code": "design_validation_failed",
            "errors": [{"pointer": pointer, "code": code}],
            "error_total": 1,
        },
    )


def _unique_ids(items: list[dict], field: str) -> None:
    seen = set()
    for index, item in enumerate(items):
        identifier = item.get("id")
        if identifier is not None:
            if identifier in seen:
                _batch_error(f"/{field}/{index}/id", "duplicate_id")
            seen.add(identifier)


def _locked_experiment(db: Session, context: CommandContext, experiment_id: UUID) -> Experiment:
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    assert_delegated_draft(experiment, context.actor)
    assert_experiment_editable(experiment, context.request.precondition)
    return experiment


def _latest_version(db: Session, factor_id: UUID) -> FactorDefinitionVersion:
    return (
        db.query(FactorDefinitionVersion)
        .filter(FactorDefinitionVersion.factor_id == factor_id)
        .order_by(FactorDefinitionVersion.version.desc())
        .limit(1)
        .one()
    )


def _capacity(
    db: Session,
    model: type[_DesignRow],
    experiment: Experiment,
    added: int,
    retired: int,
    maximum: int,
) -> None:
    current = (
        db.query(func.count(model.id))
        .filter(
            model.experiment_id == experiment.id,
            model.workspace_id == experiment.workspace_id,
            model.retired_at.is_(None),
        )
        .scalar()
    )
    resulting = current + added - retired
    if resulting > maximum and resulting > current:
        raise HTTPException(
            status_code=409, detail={"code": "experiment_capacity_exceeded", "limit": maximum}
        )


def edit_factors(db: Session, context: CommandContext, experiment_id: UUID) -> CommandResult:
    """Apply explicit factor upserts and retirements, preserving pinned versions."""
    experiment = _locked_experiment(db, context, experiment_id)
    items = context.request.body["factors"]
    _unique_ids(items, "factors")
    rows = _visible_rows(
        db,
        FactorDefinition,
        context.workspace_id,
        experiment_id,
        {item["id"] for item in items if item.get("id") is not None},
    )
    before, after, changes = {}, {}, []
    added = retired = 0
    for index, item in enumerate(items):
        row = rows.get(item.get("id"))
        if item.get("retire"):
            row = cast(FactorDefinition, row)
            if row.retired_at is None:
                before[str(row.id)] = {"retired_at": None}
                changes.append((row, None, None))
                retired += 1
            continue
        if row is not None and row.retired_at is not None:
            _batch_error(f"/factors/{index}/id", "factor_retired", status=409)
        previous = None
        content = {"unit_id": None, "dimensionless": False, "levels": None}
        if row is not None:
            version = _latest_version(db, row.id)
            old = {field: _json_value(getattr(version, field)) for field in VERSION_FIELDS}
            previous = (row, version.id, old)
            content = dict(old)
        content.update({field: item[field] for field in VERSION_FIELDS if field in item})
        if row is not None and content["kind"] != row.kind:
            _batch_error(f"/factors/{index}/kind", "factor_kind_immutable")
        if content["kind"] == "numeric":
            if content["levels"] is not None or (
                (content["unit_id"] is None) != content["dimensionless"]
            ):
                _batch_error(f"/factors/{index}", "numeric_unit_required")
            if content["unit_id"] is not None:
                unit = db.query(Unit).filter(Unit.id == content["unit_id"]).first()
                if unit is None or unit.base_unit_id is not None:
                    _batch_error(f"/factors/{index}/unit_id", "canonical_unit_required")
        elif content["unit_id"] is not None or content["dimensionless"] or not content["levels"]:
            _batch_error(f"/factors/{index}", "categorical_levels_required")
        position = item.get("position", row.position if row is not None else None)
        if previous is None:
            row = FactorDefinition(
                id=uuid4(),
                workspace_id=context.workspace_id,
                experiment_id=experiment_id,
                name=content["name"],
                kind=content["kind"],
                position=position,
            )
            added += 1
            before[str(row.id)] = None
        else:
            row, version_id, old = previous
            if old == content and row.position == position:
                continue
            before[str(row.id)] = {**old, "position": row.position, "version_id": str(version_id)}
        changes.append((row, content, position))
    _capacity(db, FactorDefinition, experiment, added, retired, PLANNING_LIMITS["factors"])
    prospective_names = [content["name"] for _, content, _ in changes if content is not None]
    if len(prospective_names) != len(set(prospective_names)):
        _batch_error("/factors", "duplicate_name")
    changed_ids = [row.id for row, _, _ in changes]
    conflicting = (
        db.query(FactorDefinition.id)
        .filter(
            FactorDefinition.experiment_id == experiment_id,
            FactorDefinition.workspace_id == context.workspace_id,
            FactorDefinition.retired_at.is_(None),
            FactorDefinition.name.in_(prospective_names),
            FactorDefinition.id.not_in(changed_ids),
        )
        .first()
    )
    if conflicting is not None:
        _batch_error("/factors", "duplicate_name")
    change_id = uuid4()
    now = utc_now()
    # The partial name index is immediate; temporary retirement permits atomic name swaps.
    for row, _, _ in changes:
        if row in db:
            row.retired_at = now
    db.flush()
    for row, content, position in changes:
        if content is None:
            after[str(row.id)] = {"retired_at": now.isoformat()}
            continue
        old_version = _latest_version(db, row.id) if row in db else None
        row.retired_at = None
        row.name, row.position = content["name"], position
        db.add(row)
        db.flush()
        old_content = (
            {field: _json_value(getattr(old_version, field)) for field in VERSION_FIELDS}
            if old_version is not None
            else None
        )
        if old_version is not None and old_content == content:
            version = old_version
        else:
            version = FactorDefinitionVersion(
                id=uuid4(),
                workspace_id=context.workspace_id,
                experiment_id=experiment_id,
                factor_id=row.id,
                version=old_version.version + 1 if old_version else 1,
                change_id=change_id,
                **{
                    **content,
                    "levels": content["levels"] if content["levels"] is not None else null(),
                },
            )
            db.add(version)
        after[str(row.id)] = {**content, "position": position, "version_id": str(version.id)}
    return publish_experiment_change(
        db,
        context,
        experiment,
        {"factors": before},
        {"factors": after} if after else {},
        change_id=change_id,
    )


def edit_units(db: Session, context: CommandContext, experiment_id: UUID) -> CommandResult:
    """Edit planned slots without assigning executions or inferring scientific roles."""
    experiment = _locked_experiment(db, context, experiment_id)
    items = context.request.body["units"]
    _unique_ids(items, "units")
    rows = _visible_rows(
        db,
        ExperimentDesignUnit,
        context.workspace_id,
        experiment_id,
        {item["id"] for item in items if item.get("id") is not None},
    )
    before, after, changes = {}, {}, []
    added = retired = 0
    for index, item in enumerate(items):
        row = rows.get(item.get("id"))
        if item.get("retire"):
            row = cast(ExperimentDesignUnit, row)
            if row.retired_at is None:
                if row.current_run_id is not None:
                    _batch_error(f"/units/{index}/id", "unit_bound", status=409)
                before[str(row.id)] = {"retired_at": None}
                changes.append((row, None))
                retired += 1
            continue
        if row is not None and row.retired_at is not None:
            _batch_error(f"/units/{index}/id", "unit_retired", status=409)
        content = (
            {field: _json_value(getattr(row, field)) for field in UNIT_FIELDS}
            if row is not None
            else {field: None for field in UNIT_FIELDS}
        )
        if row is None:
            content.update(design_role="unspecified", replicate_kind="unspecified")
        content.update({field: item[field] for field in UNIT_FIELDS if field in item})
        if row is None:
            row = ExperimentDesignUnit(
                id=uuid4(),
                workspace_id=context.workspace_id,
                experiment_id=experiment_id,
                **content,
            )
            added += 1
            before[str(row.id)] = None
        else:
            old = {field: _json_value(getattr(row, field)) for field in UNIT_FIELDS}
            if old == content:
                continue
            before[str(row.id)] = old
        changes.append((row, content))
    _capacity(
        db, ExperimentDesignUnit, experiment, added, retired, PLANNING_LIMITS["planned_units"]
    )
    placements = [
        content["placement"]
        for _, content in changes
        if content is not None and content["placement"] is not None
    ]
    if len(placements) != len(set(placements)):
        _batch_error("/units", "duplicate_placement")
    conflicting = (
        db.query(ExperimentDesignUnit.id)
        .filter(
            ExperimentDesignUnit.experiment_id == experiment_id,
            ExperimentDesignUnit.workspace_id == context.workspace_id,
            ExperimentDesignUnit.retired_at.is_(None),
            ExperimentDesignUnit.placement.in_(placements),
            ExperimentDesignUnit.id.not_in([row.id for row, _ in changes]),
        )
        .first()
    )
    if conflicting is not None:
        _batch_error("/units", "duplicate_placement")
    now = utc_now()
    # Clear affected placements before applying swaps under the immediate partial index.
    for row, content in changes:
        if row in db:
            if content is None:
                row.retired_at = now
            else:
                row.placement = None
    db.flush()
    for row, content in changes:
        if content is None:
            after[str(row.id)] = {"retired_at": now.isoformat()}
        else:
            for field, value in content.items():
                setattr(row, field, value)
            db.add(row)
            after[str(row.id)] = content
    return publish_experiment_change(
        db, context, experiment, {"units": before}, {"units": after} if after else {}
    )


def _condition_snapshot(row: ConditionAssignment) -> dict:
    return {
        field: _json_value(getattr(row, field))
        for field in (
            "id",
            "unit_id",
            "factor_id",
            "factor_version_id",
            "kind",
            "value_numeric",
            "value_categorical",
            "provenance",
            "reason",
        )
    }


def edit_conditions(db: Session, context: CommandContext, experiment_id: UUID) -> CommandResult:
    """Supersede planned or recorded assignments, retaining pinned versions and provenance."""
    experiment = _locked_experiment(db, context, experiment_id)
    items = context.request.body["assignments"]
    keys = [(item["unit_id"], item["factor_id"], item["kind"]) for item in items]
    if len(keys) != len(set(keys)):
        _batch_error("/assignments", "duplicate_cell")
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
    requested = dict(zip(keys, items, strict=True))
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
            ConditionAssignment.superseded_at.is_(None),
        )
        .limit(10000)
    )
    for row in selected:
        key = (str(row.unit_id), str(row.factor_id), row.kind)
        if key in requested:
            snapshot_bytes += len(json.dumps(_condition_snapshot(row)).encode())
            if snapshot_bytes > 8 * 1024 * 1024:
                raise HTTPException(status_code=413, detail={"code": "context_snapshot_too_large"})
            current[key] = row
    before, after, changes = {}, {}, []
    change_id = uuid4()
    now = utc_now()
    for index, (key, item) in enumerate(zip(keys, items, strict=True)):
        row = current.get(key)
        cell = ":".join(key)
        if item.get("clear"):
            if row is not None:
                before[cell] = _condition_snapshot(row)
                changes.append((row, None))
                after[cell] = {
                    "unit_id": key[0],
                    "factor_id": key[1],
                    "kind": key[2],
                    "clear": True,
                    "reason": item.get("reason"),
                }
            continue
        unit, factor, version = units[key[0]], factors[key[1]], versions[key[1]]
        if unit.retired_at is not None or factor.retired_at is not None:
            _batch_error(f"/assignments/{index}", "design_item_retired", status=409)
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
            factor_id=factor.id,
            kind=key[2],
            actor_name=context.audit.actor_name,
            actor_principal_id=context.actor.id,
            change_id=change_id,
            **content,
        )
        changes.append((row, replacement))
        after[cell] = _condition_snapshot(replacement)
    for row, _ in changes:
        if row is not None:
            row.superseded_at = now
            row.superseded_by_change_id = change_id
    db.flush()
    for _, replacement in changes:
        if replacement is not None:
            db.add(replacement)
    return publish_experiment_change(
        db,
        context,
        experiment,
        {"assignments": before},
        {"assignments": after} if after else {},
        change_id=change_id,
    )
