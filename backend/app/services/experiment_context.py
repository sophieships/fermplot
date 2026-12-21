"""Coherent bounded authored context for immutable study completion evidence."""

import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Select, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session

from app.core.digests import ASCII_SPACED, canonical_bytes
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.core.study_limits import CONTEXT_BYTES
from app.models.domain import (
    ConditionAssignment,
    Experiment,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    ExperimentUnitBinding,
    FactorDefinition,
    FactorDefinitionVersion,
    Run,
    Unit,
)
from app.services.experiment_conditions import current_condition_assignment
from app.services.scientific_catalog import read_catalog_epoch

PAGE_SIZE = 200

type ContextRow = dict[str, Any]
type ContextSelect = Select[*tuple[Any, ...]]
type ContextReader = Callable[[ContextSelect], list[ContextRow]]


def context_json_value(value: object) -> object:
    """Preserve exact decimals and identities as portable strings in retained evidence."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (UUID, Decimal)):
        return str(value)
    return value


def _field_value(key: str, value: object) -> object:
    return (
        str(value)
        if key.endswith(("_revision", "_numerator", "_denominator")) and value is not None
        else context_json_value(value)
    )


def _context_document(value: object) -> object:
    if isinstance(value, dict):
        return {key: _context_document(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_context_document(item) for item in value]
    return context_json_value(value)


def encoded_context(value: Mapping[str, object], *, maximum: int = CONTEXT_BYTES) -> bytes:
    """Serialize complete evidence, rejecting an oversized payload before publication."""
    encoded = canonical_bytes(_context_document(value), ASCII_SPACED)
    if len(encoded) > maximum:
        raise HTTPException(413, detail={"code": "context_snapshot_too_large", "limit": maximum})
    return encoded


def _pages(db: Session, statement: ContextSelect) -> Iterator[Sequence[RowMapping]]:
    offset = 0
    while True:
        rows = db.execute(statement.limit(PAGE_SIZE).offset(offset)).mappings().all()
        yield rows
        if len(rows) < PAGE_SIZE:
            break
        offset += PAGE_SIZE


def context_reader(db: Session) -> ContextReader:
    """Return a statement reader that charges every row to one cumulative context budget."""
    byte_count = 0

    def read(statement: ContextSelect) -> list[ContextRow]:
        nonlocal byte_count
        output = []
        for page in _pages(db, statement):
            for row in page:
                value = {key: _field_value(key, item) for key, item in row.items()}
                byte_count += len(json.dumps(value, default=context_json_value).encode()) + 2
                if byte_count > CONTEXT_BYTES:
                    raise HTTPException(413, detail={"code": "context_snapshot_too_large"})
                output.append(value)
        return output

    return read


def active_factor_versions(experiment: Experiment) -> Select[FactorDefinitionVersion]:
    """Select the current version of each nonretired factor in this experiment."""
    return (
        select(FactorDefinitionVersion)
        .join(FactorDefinition, FactorDefinition.id == FactorDefinitionVersion.factor_id)
        .where(
            FactorDefinition.experiment_id == experiment.id,
            FactorDefinition.workspace_id == experiment.workspace_id,
            FactorDefinition.retired_at.is_(None),
        )
        .ext(distinct_on(FactorDefinitionVersion.factor_id))
        .order_by(FactorDefinitionVersion.factor_id, FactorDefinitionVersion.version.desc())
    )


def study_context(
    db: Session,
    experiment: Experiment,
    read: ContextReader,
    runs: list[ContextRow],
    units: list[ContextRow] | None = None,
) -> dict[str, object]:
    """Assemble authored context for the whole study, or for ``units`` in display order.

    The whole study is read in identity order with every factor. A selection keeps the
    caller's unit order, its active conditions, and the factors that are current or pinned.
    """
    epoch = read_catalog_epoch(db)
    scope = {"experiment_id": experiment.id, "workspace_id": experiment.workspace_id}
    conditions = (
        select(ConditionAssignment.__table__)
        .filter_by(**scope)
        .where(current_condition_assignment())
    )
    factors = select(FactorDefinition.__table__).filter_by(**scope)
    if units is None:
        units = read(
            select(ExperimentDesignUnit.__table__)
            .filter_by(**scope)
            .order_by(ExperimentDesignUnit.id)
        )
        conditions = conditions.order_by(ConditionAssignment.id)
        factors = factors.order_by(FactorDefinition.id)
        version_order = (FactorDefinitionVersion.id,)
    else:
        conditions = conditions.where(ConditionAssignment.unit_id.in_([row["id"] for row in units]))
        factors = factors.where(
            or_(
                FactorDefinition.retired_at.is_(None),
                FactorDefinition.id.in_(
                    conditions.with_only_columns(ConditionAssignment.factor_id)
                ),
            )
        ).order_by(FactorDefinition.position, FactorDefinition.id)
        conditions = conditions.order_by(
            ConditionAssignment.unit_id,
            ConditionAssignment.factor_id,
            ConditionAssignment.kind,
            ConditionAssignment.id,
        )
        version_order = (FactorDefinitionVersion.factor_id, FactorDefinitionVersion.version)
    latest = active_factor_versions(experiment).with_only_columns(FactorDefinitionVersion.id)
    pinned = conditions.with_only_columns(ConditionAssignment.factor_version_id).order_by(None)
    context: dict[str, object] = {
        "schema_version": 1,
        "catalogue_epoch": str(epoch),
        "experiment": {
            column.name: _field_value(
                column.name,
                getattr(
                    experiment, "experiment_metadata" if column.name == "metadata" else column.name
                ),
            )
            for column in Experiment.__table__.columns
        },
        "design_units": units,
        "conditions": read(conditions),
        "factors": read(factors),
        "factor_versions": read(
            select(FactorDefinitionVersion.__table__)
            .where(
                or_(
                    FactorDefinitionVersion.id.in_(latest),
                    FactorDefinitionVersion.id.in_(pinned),
                )
            )
            .order_by(*version_order)
        ),
        "runs": runs,
    }
    factor_versions = context["factor_versions"]
    remaining = {row["unit_id"] for row in factor_versions if row["unit_id"] is not None}
    seen = set()
    catalogue_units = []
    while remaining:
        selected = sorted(remaining - seen)
        if not selected:
            break
        seen.update(selected)
        for start in range(0, len(selected), PAGE_SIZE):
            chunk = selected[start : start + PAGE_SIZE]
            catalogue_units.extend(
                read(select(Unit.__table__).where(Unit.id.in_(chunk)).order_by(Unit.id))
            )
        remaining = {
            row["base_unit_id"] for row in catalogue_units if row["base_unit_id"] is not None
        } - seen
    context["catalogue_units"] = sorted(catalogue_units, key=lambda row: row["id"])
    return context


def capture_experiment_context(db: Session, experiment: Experiment) -> dict[str, Any]:
    """Freeze context and native unit definitions under the caller's experiment lock.

    Runs are locked in UUID order before reading their status and revision. Every SQL
    page participates in the caller's transaction budget. The caller must fence the
    captured catalogue epoch after acquiring every remaining publication lock.
    """
    scope = {"experiment_id": experiment.id, "workspace_id": experiment.workspace_id}
    reference_ids = select(ExperimentReferenceRun.run_id).where(
        ExperimentReferenceRun.experiment_id == experiment.id,
        ExperimentReferenceRun.workspace_id == experiment.workspace_id,
        ExperimentReferenceRun.removed_at.is_(None),
    )
    read = context_reader(db)
    runs = read(
        select(Run.__table__)
        .where(
            Run.workspace_id == experiment.workspace_id,
            or_(Run.experiment_id == experiment.id, Run.id.in_(reference_ids)),
        )
        .order_by(Run.id)
        .with_for_update()
    )
    if not any(
        row["experiment_id"] == str(experiment.id) and row["status"] != ARCHIVED_RUN_STATUS
        for row in runs
    ):
        raise HTTPException(409, detail={"code": "completion_requires_home_execution"})
    context = study_context(db, experiment, read, runs)
    for key, model, predicate in (
        ("bindings", ExperimentUnitBinding, ExperimentUnitBinding.unbound_at.is_(None)),
        ("references", ExperimentReferenceRun, ExperimentReferenceRun.removed_at.is_(None)),
    ):
        context[key] = read(
            select(model.__table__).filter_by(**scope).where(predicate).order_by(model.id)
        )
    encoded_context(context)
    return context
