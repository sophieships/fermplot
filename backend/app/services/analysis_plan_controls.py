"""Resolve comparison controls from complete planned values, including unbound units."""

from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.study_levels import study_level_label
from app.models.analysis_plans import ExperimentAnalysisPlanRevision
from app.models.domain import (
    ConditionAssignment,
    ExperimentDesignUnit,
    FactorDefinition,
    SampleRole,
)
from app.schemas.analysis_plans import AnalysisPlanControl, ControlFactor, ControlPreview


def _control(has_control: bool, factors: list[ControlFactor]) -> AnalysisPlanControl:
    if not has_control:
        return AnalysisPlanControl(status="none", factors=[])
    resolved = factors and all(item.value is not None for item in factors)
    return AnalysisPlanControl(status="identified" if resolved else "ambiguous", factors=factors)


def saved_control(row: ExperimentAnalysisPlanRevision) -> AnalysisPlanControl | None:
    if row.has_control is None:
        return None
    return _control(
        row.has_control,
        [
            ControlFactor(
                factor_id=item.factor_id, factor_name=item.control_name, value=item.control_value
            )
            for item in row.factor_codings
            if item.control_name is not None
        ],
    )


def control_changed(before: AnalysisPlanControl, after: AnalysisPlanControl) -> bool:
    return before.status != after.status or {
        item.factor_id: item.value for item in before.factors
    } != {item.factor_id: item.value for item in after.factors}


def _resolve(
    units: set[UUID], names: dict[UUID, str], values: dict[tuple[UUID, UUID], str | None]
) -> AnalysisPlanControl:
    factors = []
    if units:
        for identity, name in sorted(names.items()):
            levels = {values.get((unit, identity)) for unit in units}
            factors.append(
                ControlFactor(
                    factor_id=identity,
                    factor_name=name,
                    value=levels.pop() if len(levels) == 1 else None,
                )
            )
    return _control(bool(units), factors)


def control_preview(
    db: Session, workspace_id: UUID, experiment_id: UUID, edits: Mapping[str, Any]
) -> ControlPreview:
    """Compare the whole active design with one proposed batch, independent of paging."""
    unit, factor, cell = ExperimentDesignUnit, FactorDefinition, ConditionAssignment
    controls = set(
        db.scalars(
            select(unit.id).where(
                unit.workspace_id == workspace_id,
                unit.experiment_id == experiment_id,
                unit.retired_at.is_(None),
                unit.sample_role == SampleRole.CONTROL,
            )
        )
    )
    proposed = controls.copy()
    for item in edits.get("units", ()):
        identity = UUID(item["id"]) if item.get("id") else uuid4()
        if item.get("retire") or item.get("sample_role") in ("treatment", "blank"):
            proposed.discard(identity)
        elif item.get("sample_role") == "control":
            proposed.add(identity)
    if not (controls or proposed):
        empty = _control(False, [])
        return ControlPreview(before=empty, after=empty, changed=False)
    names = {
        key: name
        for key, name in db.execute(
            select(factor.id, factor.name).where(
                factor.workspace_id == workspace_id,
                factor.experiment_id == experiment_id,
                factor.retired_at.is_(None),
            )
        )
    }
    values = {
        (uid, fid): study_level_label(number) if number is not None else label
        for uid, fid, number, label in db.execute(
            select(cell.unit_id, cell.factor_id, cell.value_numeric, cell.value_categorical).where(
                cell.workspace_id == workspace_id,
                cell.experiment_id == experiment_id,
                cell.unit_id.in_(controls | proposed),
                cell.factor_id.in_(names),
                cell.kind == "planned",
                cell.superseded_at.is_(None),
            )
        )
    }
    before = _resolve(controls, names, values)
    if not edits:
        return ControlPreview(before=before, after=before, changed=False)
    for item in edits.get("factors", ()):
        identity = UUID(item["id"]) if item.get("id") else uuid4()
        if item.get("retire"):
            names.pop(identity, None)
        elif "name" in item:
            names[identity] = item["name"]
    for item in edits.get("assignments", ()):
        if item["kind"] == "planned":
            number = item.get("value_numeric")
            values[UUID(item["unit_id"]), UUID(item["factor_id"])] = (
                study_level_label(number) if number is not None else item.get("value_categorical")
            )
    after = _resolve(proposed, names, values)
    return ControlPreview(before=before, after=after, changed=control_changed(before, after))
