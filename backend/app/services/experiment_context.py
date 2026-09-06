"""Coherent bounded authored context for immutable study completion evidence."""

import json
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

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
from app.services.scientific_catalog import fence_catalog_epoch, read_catalog_epoch

CONTEXT_BYTES = 8 * 1024 * 1024
MANIFEST_BYTES = 16 * 1024 * 1024
PAGE_SIZE = 200


def context_json_value(value):
    """Preserve exact decimals and identities as portable strings in retained evidence."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (UUID, Decimal)):
        return str(value)
    return value


def _field_value(key, value):
    return (
        str(value)
        if key.endswith(("_revision", "_numerator", "_denominator")) and value is not None
        else context_json_value(value)
    )


def encoded_context(value: dict, *, maximum: int = CONTEXT_BYTES) -> bytes:
    """Serialize complete evidence, rejecting an oversized payload before publication."""
    encoded = json.dumps(value, sort_keys=True, default=context_json_value).encode()
    if len(encoded) > maximum:
        raise HTTPException(413, detail={"code": "context_snapshot_too_large", "limit": maximum})
    return encoded


def _pages(db, statement):
    offset = 0
    while True:
        rows = db.execute(statement.limit(PAGE_SIZE).offset(offset)).mappings().all()
        yield rows
        if len(rows) < PAGE_SIZE:
            break
        offset += PAGE_SIZE


def capture_experiment_context(db: Session, experiment: Experiment) -> dict:
    """Freeze context and native unit definitions under the caller's experiment lock.

    Runs are locked in UUID order before reading their status and revision. Every SQL
    page participates in the caller's transaction budget. The catalogue's shared epoch
    fence is acquired last and retained through completion publication.
    """
    epoch = read_catalog_epoch(db)
    scope = {"experiment_id": experiment.id, "workspace_id": experiment.workspace_id}
    reference_ids = select(ExperimentReferenceRun.run_id).where(
        ExperimentReferenceRun.experiment_id == experiment.id,
        ExperimentReferenceRun.workspace_id == experiment.workspace_id,
        ExperimentReferenceRun.removed_at.is_(None),
    )
    run_statement = (
        select(Run.__table__)
        .where(
            Run.workspace_id == experiment.workspace_id,
            or_(Run.experiment_id == experiment.id, Run.id.in_(reference_ids)),
        )
        .order_by(Run.id)
        .with_for_update()
    )
    context = {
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
    }
    byte_count = len(encoded_context(context))

    def append_pages(name, statement):
        nonlocal byte_count
        output = []
        context[name] = output
        for page in _pages(db, statement):
            for row in page:
                value = {key: _field_value(key, item) for key, item in row.items()}
                byte_count += len(json.dumps(value, default=context_json_value).encode()) + 2
                if byte_count > CONTEXT_BYTES:
                    raise HTTPException(413, detail={"code": "context_snapshot_too_large"})
                output.append(value)
        return output

    runs = append_pages("runs", run_statement)
    if not any(
        row["experiment_id"] == str(experiment.id) and row["status"] != "archived" for row in runs
    ):
        raise HTTPException(409, detail={"code": "completion_requires_home_execution"})

    for key, model, predicate in (
        ("design_units", ExperimentDesignUnit, None),
        ("factors", FactorDefinition, None),
        ("conditions", ConditionAssignment, ConditionAssignment.superseded_at.is_(None)),
        ("bindings", ExperimentUnitBinding, ExperimentUnitBinding.unbound_at.is_(None)),
        ("references", ExperimentReferenceRun, ExperimentReferenceRun.removed_at.is_(None)),
    ):
        statement = select(model.__table__).filter_by(**scope).order_by(model.id)
        if predicate is not None:
            statement = statement.where(predicate)
        append_pages(key, statement)

    latest = (
        select(FactorDefinitionVersion.id)
        .join(FactorDefinition, FactorDefinition.id == FactorDefinitionVersion.factor_id)
        .where(
            FactorDefinition.experiment_id == experiment.id,
            FactorDefinition.workspace_id == experiment.workspace_id,
            FactorDefinition.retired_at.is_(None),
        )
        .distinct(FactorDefinitionVersion.factor_id)
        .order_by(FactorDefinitionVersion.factor_id, FactorDefinitionVersion.version.desc())
    )
    pinned = select(ConditionAssignment.factor_version_id).where(
        ConditionAssignment.experiment_id == experiment.id,
        ConditionAssignment.workspace_id == experiment.workspace_id,
        ConditionAssignment.superseded_at.is_(None),
    )
    versions = append_pages(
        "factor_versions",
        select(FactorDefinitionVersion.__table__)
        .where(or_(FactorDefinitionVersion.id.in_(latest), FactorDefinitionVersion.id.in_(pinned)))
        .order_by(FactorDefinitionVersion.id),
    )
    remaining = {row["unit_id"] for row in versions if row["unit_id"] is not None}
    seen = set()
    units = []
    while remaining:
        selected = sorted(remaining - seen)
        if not selected:
            break
        seen.update(selected)
        for start in range(0, len(selected), PAGE_SIZE):
            chunk = selected[start : start + PAGE_SIZE]
            units.extend(
                append_pages(
                    "catalogue_units_page",
                    select(Unit.__table__).where(Unit.id.in_(chunk)).order_by(Unit.id),
                )
            )
        remaining = {row["base_unit_id"] for row in units if row["base_unit_id"] is not None} - seen
    context.pop("catalogue_units_page", None)
    context["catalogue_units"] = sorted(units, key=lambda row: row["id"])
    encoded_context(context)
    fence_catalog_epoch(db, epoch)
    return context
