"""Fit the study effects model to each response of a prepared study, on read.

Runs become units by their design declarations, a fit sees only current values, and
nothing is stored: each response carries a digest of its inputs instead
(``docs/contracts/study-effects.md``).
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.study_limits import PREPARED_BYTES
from app.kernel.refusals import RefusalKind
from app.models.domain import (
    ExperimentResponseDefinition,
    FactorDefinition,
    FactorDefinitionVersion,
)
from app.schemas.prepared_study import (
    PreparedCell,
    PreparedResponse,
    PreparedRun,
    PreparedSelection,
    PreparedStudy,
    PreparedUnit,
)
from app.schemas.study_effects import (
    EffectsCell,
    EffectsEffect,
    EffectsExclusion,
    EffectsFit,
    EffectsLeftOut,
    EffectsMargin,
    EffectsOutlierTest,
    EffectsOutlierUnavailable,
    EffectsRefusal,
    EffectsTerm,
    EffectsUnit,
    ResponseEffects,
    StudyEffectsRead,
)
from app.services.experiment_refusals import ExperimentRefused
from app.services.prepared_matrix_values import current_value
from app.services.prepared_study import prepare_study
from app.services.study_effects import (
    STUDY_MODEL_VERSION,
    CellBudgetExceeded,
    Refusal,
    Scale,
    StudyEffects,
    StudyUnit,
    UnitFit,
    fit_study_effects,
)
from app.services.study_outliers import OutlierTest, OutlierUnavailableReason
from app.services.study_summary import cohort_exclusion, output_unit


@dataclass(frozen=True, slots=True)
class ActiveFactor:
    """A factor that is not retired: its stable id, current name and latest version."""

    id: UUID
    name: str
    version: int


@dataclass(frozen=True, slots=True)
class _Unit:
    unit_id: str
    name: str
    runs: tuple[PreparedRun, ...]
    block: str | None
    levels: tuple[str, ...]
    declared: bool
    centre: bool


@dataclass(slots=True)
class _Design:
    units: list[_Unit] | None = None
    exclusions: Counter[EffectsExclusion] = field(default_factory=Counter)
    refusal: EffectsRefusal | None = None


def _exclusion(run: PreparedRun) -> EffectsExclusion | None:
    reason = cohort_exclusion(run)
    if reason is None and run.unit is not None and run.unit.design_role == "validation":
        return "validation"
    return reason


def _levels(unit: PreparedUnit, factors: Sequence[ActiveFactor]) -> tuple[str, ...] | None:
    planned = {item.factor_id: item for item in unit.conditions if item.kind == "planned"}
    levels = []
    for factor in factors:
        item = planned.get(factor.id)
        if item is not None and item.value_numeric is not None:
            levels.append(format(Decimal(item.value_numeric).normalize(), "f"))
        elif item is not None and item.value_categorical is not None:
            levels.append(item.value_categorical)
        else:
            return None
    return tuple(levels)


def _design(study: PreparedStudy, factors: Sequence[ActiveFactor]) -> _Design:
    design = _Design()
    members: dict[tuple[str, str], list[tuple[PreparedRun, PreparedUnit]]] = {}
    for run in study.rows:
        reason = _exclusion(run)
        if reason is not None:
            design.exclusions[reason] += 1
        elif (unit := run.unit) is not None:
            group = unit.replicate_group if unit.replicate_kind == "grouped" else None
            key = ("group", group) if group is not None else ("unit", str(unit.id))
            members.setdefault(key, []).append((run, unit))
    units = []
    for (kind, name), pairs in sorted(members.items()):
        shapes = {(unit.block_label, _levels(unit, factors)) for _, unit in pairs}
        if len(shapes) > 1:
            design.refusal = design.refusal or EffectsRefusal(
                reason="replicate_group_inconsistent", replicate_group=name
            )
            continue
        ((block, levels),) = shapes
        if levels is None:
            design.exclusions["levels_missing"] += len(pairs)
            continue
        unit_id, name = min((str(unit.id), run.name) for run, unit in pairs)
        units.append(
            _Unit(
                unit_id=unit_id,
                name=name,
                runs=tuple(sorted((run for run, _ in pairs), key=lambda run: run.id)),
                block=block,
                levels=levels,
                declared=kind == "group" or pairs[0][1].replicate_kind == "independent",
                centre=all(unit.design_role == "center_point" for _, unit in pairs),
            )
        )
    if design.refusal is not None:
        return design
    grid = [
        {unit.levels[index] for unit in units if not unit.centre} for index in range(len(factors))
    ]
    design.units = []
    for unit in sorted(units, key=lambda unit: unit.unit_id):
        if unit.centre and any(level not in grid[i] for i, level in enumerate(unit.levels)):
            design.exclusions["centre_point_off_grid"] += len(unit.runs)
        else:
            design.units.append(unit)
    undeclared = next((unit for unit in design.units if not unit.declared), None)
    if not factors:
        design.refusal = EffectsRefusal(reason="no_factors")
    elif undeclared is not None:
        design.refusal = EffectsRefusal(
            reason="undeclared_replicates",
            unit_id=undeclared.unit_id,
            unit_name=undeclared.name,
        )
    return design


def _cell(run: PreparedRun, response_id: UUID) -> PreparedCell:
    return next(cell for cell in run.cells if cell.response_id == response_id)


def _cell_inputs(cell: PreparedCell) -> dict[str, object]:
    return {
        "result": cell.analysis_result_id,
        "freshness": cell.freshness,
        "reasons": sorted(cell.freshness_reasons),
    }


def _digest(
    units: list[_Unit], factors: Sequence[ActiveFactor], response_id: UUID, scale: Scale
) -> str:
    return canonical_digest(
        {
            "model_version": STUDY_MODEL_VERSION,
            "scale": scale.value,
            "factors": [{"id": factor.id, "version": factor.version} for factor in factors],
            "units": [
                {
                    "id": unit.unit_id,
                    "block": unit.block,
                    "replicates_declared": unit.declared,
                    "levels": {
                        str(factor.id): level
                        for factor, level in zip(factors, unit.levels, strict=True)
                    },
                    "cells": {
                        str(run.id): _cell_inputs(_cell(run, response_id)) for run in unit.runs
                    },
                }
                for unit in units
            ],
        },
        ARTIFACT_V1,
    )


def _refusal(refusal: Refusal, units: list[_Unit]) -> EffectsRefusal:
    return EffectsRefusal(
        reason=refusal.reason.value,
        unit_id=refusal.unit_id,
        unit_name=next((unit.name for unit in units if unit.unit_id == refusal.unit_id), None),
        factors=list(refusal.factors),
        levels=list(refusal.levels),
    )


def _outlier_payload(
    test: OutlierTest | OutlierUnavailableReason, names: Mapping[str, str]
) -> EffectsOutlierTest | EffectsOutlierUnavailable:
    if isinstance(test, OutlierUnavailableReason):
        return EffectsOutlierUnavailable(kind="unavailable", reason=test.value)
    return EffectsOutlierTest(
        kind="tested",
        unit_id=test.unit_id,
        unit_name=names[test.unit_id],
        studentized_residual=test.studentized_residual,
        df=test.df,
        p_value=test.p_value,
        adjusted_p_value=test.adjusted_p_value,
        significance_level=test.significance_level,
        flagged=test.flagged,
    )


def _fit(effects: StudyEffects, units: list[_Unit]) -> EffectsFit:
    runs = {unit.unit_id: [run.id for run in unit.runs] for unit in units}
    names = {unit.unit_id: unit.name for unit in units}

    def unit(fitted: UnitFit) -> EffectsUnit:
        return EffectsUnit(
            unit_id=fitted.unit_id,
            unit_name=names[fitted.unit_id],
            run_ids=runs[fitted.unit_id],
            response=fitted.response,
            value_count=fitted.value_count,
            standardised_residual=fitted.standardised_residual,
        )

    exact = effects.residual_sum_of_squares == 0
    return EffectsFit(
        model_version=effects.model_version,
        scale=effects.scale.value,
        factors=list(effects.factors),
        residual_sd=effects.residual_sd,
        residual_df=effects.residual_df,
        residual_sum_of_squares=effects.residual_sum_of_squares,
        terms=[
            EffectsTerm(
                factors=list(term.factors),
                sum_of_squares=term.sum_of_squares,
                numerator_df=term.numerator_df,
                denominator_df=term.denominator_df,
                f_statistic=None if exact else term.f_statistic,
                p_value=term.p_value,
                resolved=term.resolved,
            )
            for term in effects.terms
        ],
        cells=[
            EffectsCell(
                levels=list(cell.levels),
                units=cell.units,
                estimate=cell.estimate,
                low=cell.low,
                high=cell.high,
            )
            for cell in effects.cells
        ],
        margins=[
            EffectsMargin(
                factor=margin.factor,
                level=margin.level,
                estimate=margin.estimate,
                low=margin.low,
                high=margin.high,
            )
            for margin in effects.margins
        ],
        effects=[
            EffectsEffect(
                factor=effect.factor,
                level=effect.level,
                reference=effect.reference,
                estimate=effect.estimate,
                low=effect.low,
                high=effect.high,
                smallest_resolvable=effect.smallest_resolvable,
                resolved=effect.resolved,
            )
            for effect in effects.effects
        ],
        units=[unit(fitted) for fitted in effects.units],
        left_out=[
            EffectsLeftOut(
                unit_id=left.unit_id,
                unit_name=names[left.unit_id],
                run_ids=runs[left.unit_id],
                reason=left.reason.value,
            )
            for left in effects.left_out
        ],
        outlier_test=_outlier_payload(effects.outlier_test, names),
    )


def _response_effects(
    study: PreparedStudy,
    response: PreparedResponse,
    design: _Design,
    factors: Sequence[ActiveFactor],
    scale: Scale,
    max_cells: int,
) -> ResponseEffects:
    def entry(**outcome) -> ResponseEffects:
        return ResponseEffects(
            response_id=response.id,
            label=response.label,
            scale=scale.value,
            output_unit=output_unit(study, response.id),
            inputs_digest=None if units is None else _digest(units, factors, response.id, scale),
            exclusions=dict(design.exclusions),
            **outcome,
        )

    units = design.units
    if units is None or design.refusal is not None:
        return entry(outcome="refused", refusal=design.refusal)
    cells = [[_cell(run, response.id) for run in unit.runs] for unit in units]
    if any(cell.freshness != "current" for row in cells for cell in row):
        return entry(outcome="withheld", withheld="responses_not_current")
    values = [[current_value(cell) for cell in row] for row in cells]
    if all(value is None for row in values for value in row):
        return entry(outcome="withheld", withheld="no_current_values")
    names = [factor.name for factor in factors]
    result = fit_study_effects(
        [
            StudyUnit(
                unit.unit_id,
                unit.block,
                dict(zip(names, unit.levels, strict=True)),
                row,
                unit.declared,
            )
            for unit, row in zip(units, values, strict=True)
        ],
        names,
        scale,
        max_cells=max_cells,
    )
    if isinstance(result, Refusal):
        return entry(outcome="refused", refusal=_refusal(result, units))
    return entry(outcome="fitted", fit=_fit(result, units))


def study_effects(
    study: PreparedStudy, factors: Sequence[ActiveFactor], scales: Mapping[UUID, Scale]
) -> StudyEffectsRead:
    """Fit each response of a complete prepared study on its declared scale.

    Raises:
        ExperimentRefused: the cohort is incomplete, or the result exceeds the
            prepared-payload ceiling.
    """
    if not study.cohort_complete or len(study.rows) != study.totals.runs:
        raise ExperimentRefused("prepared_cohort_incomplete", RefusalKind.CONFLICT)
    design = _design(study, factors)
    min_cell_bytes = len(
        EffectsCell(
            levels=[""] * len(factors), units=0, estimate=0, low=0, high=0
        ).model_dump_json()
    )
    remaining_cells = PREPARED_BYTES // min_cell_bytes
    responses = []
    for item in study.responses:
        try:
            response = _response_effects(
                study, item, design, factors, scales[item.id], remaining_cells
            )
        except CellBudgetExceeded as exc:
            raise ExperimentRefused("prepared_payload_too_large", RefusalKind.TOO_LARGE) from exc
        responses.append(response)
        if response.fit is not None:
            remaining_cells -= len(response.fit.cells)
    result = StudyEffectsRead(
        experiment_id=study.experiment_id,
        record_revision=study.record_revision,
        context_revision=study.context_revision,
        model_version=STUDY_MODEL_VERSION,
        active_responses=study.totals.active_responses,
        responses=responses,
    )
    if len(result.model_dump_json().encode()) > PREPARED_BYTES:
        raise ExperimentRefused("prepared_payload_too_large", RefusalKind.TOO_LARGE)
    return result


def active_factors(db: Session, workspace_id: UUID, experiment_id: UUID) -> list[ActiveFactor]:
    """Return the study's factors that are not retired, in position order."""
    latest = (
        select(func.max(FactorDefinitionVersion.version))
        .where(FactorDefinitionVersion.factor_id == FactorDefinition.id)
        .correlate(FactorDefinition)
        .scalar_subquery()
    )
    rows = db.execute(
        select(FactorDefinition.id, FactorDefinition.name, latest)
        .where(
            FactorDefinition.workspace_id == workspace_id,
            FactorDefinition.experiment_id == experiment_id,
            FactorDefinition.retired_at.is_(None),
        )
        .order_by(FactorDefinition.position, FactorDefinition.id)
    ).all()
    return [ActiveFactor(identity, name, version) for identity, name, version in rows]


def read_study_effects(
    db: Session, workspace_id: UUID, experiment_id: UUID, selection: PreparedSelection
) -> StudyEffectsRead:
    """Read a complete study and fit its selected responses, every active one by default."""
    active = db.execute(
        select(ExperimentResponseDefinition.id, ExperimentResponseDefinition.analysis_scale)
        .where(
            ExperimentResponseDefinition.workspace_id == workspace_id,
            ExperimentResponseDefinition.experiment_id == experiment_id,
            ExperimentResponseDefinition.retired_at.is_(None),
        )
        .order_by(ExperimentResponseDefinition.position, ExperimentResponseDefinition.id)
    ).all()
    scales = {identity: Scale(scale) for identity, scale in active}
    if selection.response_ids is None:
        selection = selection.model_copy(update={"response_ids": list(scales) or None})
    study = prepare_study(db, workspace_id, experiment_id, selection)
    return study_effects(study, active_factors(db, workspace_id, experiment_id), scales)
