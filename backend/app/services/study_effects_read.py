"""Fit current responses of a prepared study under its analysis plan."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from pydantic import JsonValue

from app.core.analysis_choice_types import FactName
from app.core.analysis_choices import ChoiceKey
from app.core.choice_records import EffectiveChoice, effect_choices
from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.study_levels import ordered_study_levels
from app.core.study_limits import PREPARED_BYTES
from app.kernel.refusals import RefusalKind
from app.schemas.analysis_choice_records import ConventionOrigin, PersonOrigin
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.analysis_plans import EffectsModel, EffectsModelSuggestion
from app.schemas.prepared_study import (
    PreparedCell,
    PreparedResponse,
    PreparedRun,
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
    EffectsNotCurrentRun,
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
from app.services.study_effects import (
    STUDY_MODEL_VERSION,
    CellBudgetExceeded,
    Refusal,
    Scale,
    StudyEffects,
    StudyEffectsDesign,
    StudyUnit,
    UnitFit,
    fit_effects_design,
)
from app.services.study_outliers import OutlierTest, OutlierUnavailableReason
from app.services.study_summary import cohort_exclusion, output_unit


@dataclass(frozen=True, slots=True)
class ActiveFactor:
    """An active factor's identity, current name, and version."""

    id: UUID
    name: str
    version: int


@dataclass(frozen=True, slots=True)
class EffectsPlan:
    """The current plan revision and its pinned convention."""

    revision: int
    convention_version: int
    convention: AnalysisConventionsV1
    model: EffectsModel | None = None
    model_origin: PersonOrigin | None = None


@dataclass(frozen=True, slots=True)
class EffectsScale:
    """A response's immutable scale and the origin of a log-scale choice."""

    scale: Scale
    origin: PersonOrigin | None = None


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


def _design(runs: Sequence[PreparedRun], factors: Sequence[ActiveFactor]) -> _Design:
    design = _Design()
    members: dict[tuple[str, str], list[tuple[PreparedRun, PreparedUnit]]] = {}
    for run in runs:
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


def _select_model(
    design: _Design, factors: Sequence[ActiveFactor], model: EffectsModel | None
) -> StudyEffectsDesign | None:
    if design.refusal is not None or design.units is None:
        return None
    names = [factor.name for factor in factors]
    return StudyEffectsDesign(
        [
            StudyUnit(
                unit.unit_id, unit.block, dict(zip(names, unit.levels, strict=True)), (), True
            )
            for unit in design.units
        ],
        names,
        model,
    )


def effects_model_suggestion(
    runs: Sequence[PreparedRun], factors: Sequence[ActiveFactor]
) -> EffectsModelSuggestion | None:
    """Suggest terms from the same declared units that Effects admits."""
    design = _design(runs, factors)
    selection = _select_model(design, factors, None) if design.units else None
    if selection is None:
        return None
    return EffectsModelSuggestion(
        model=selection.suggestion,
        reason="screening_design" if selection.screening else "supports_two_factor_interactions",
    )


def _cell(run: PreparedRun, response_id: UUID) -> PreparedCell:
    return next(cell for cell in run.cells if cell.response_id == response_id)


def _cell_inputs(cell: PreparedCell) -> dict[str, object]:
    return {
        "result": cell.analysis_result_id,
        "freshness": cell.freshness,
        "reasons": sorted(cell.freshness_reasons),
    }


def _digest(
    units: list[_Unit],
    factors: Sequence[ActiveFactor],
    response_id: UUID,
    scale: Scale,
    plan: EffectsPlan,
) -> str:
    return canonical_digest(
        {
            "model_version": STUDY_MODEL_VERSION,
            "analysis_plan_revision": plan.revision,
            "convention_version": plan.convention_version,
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
        model=effects.model,
        scale=effects.scale.value,
        comparison_family=effects.comparison_family,
        test_level=effects.test_level,
        power=effects.power,
        screening=effects.screening,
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
        omitted_interactions=list(effects.omitted_interactions),
        cells=[
            EffectsCell(
                levels=list(cell.levels),
                units=cell.units,
                run=cell.run,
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
                resolution_threshold=effect.resolution_threshold,
                detectable_effect=effect.detectable_effect,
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


def _design_facts(
    study: PreparedStudy,
    design: _Design,
    factors: Sequence[ActiveFactor],
    selection: StudyEffectsDesign | None,
) -> dict[FactName, JsonValue]:
    facts: dict[FactName, JsonValue] = {
        "run_cohort_membership": {
            "home_runs": study.totals.home_runs,
            "references": study.totals.references,
        },
    }
    if (units := design.units) is not None:
        blocks = {unit.block for unit in units}
        facts["design_blocks_and_factors"] = {
            "blocks": sorted(blocks, key=lambda block: (block is not None, block)),
            "factors": [factor.name for factor in factors],
            "screening": selection.screening if selection is not None else None,
        }
        levels: dict[str, JsonValue] = {
            factor.name: list[JsonValue](
                ordered_study_levels({unit.levels[index] for unit in units})
            )
            for index, factor in enumerate(factors)
        }
        facts["design_levels"] = levels
        facts["replicate_membership"] = {
            "units": len(units),
            "runs_per_unit": dict(Counter(str(len(unit.runs)) for unit in units)),
        }
    return facts


def _response_effects(
    study: PreparedStudy,
    response: PreparedResponse,
    design: _Design,
    factors: Sequence[ActiveFactor],
    response_scale: EffectsScale,
    max_cells: int,
    plan: EffectsPlan | None,
    selection: StudyEffectsDesign | None,
    design_facts: Mapping[FactName, JsonValue],
) -> ResponseEffects:
    scale = response_scale.scale
    requested_model = plan.model if plan is not None else None
    model = requested_model or (selection.model if selection is not None else None)
    model_origin = plan.model_origin if plan is not None else None
    effective: dict[ChoiceKey, EffectiveChoice | None] = {
        "analysis_scale": (scale.value, response_scale.origin),
        "effects_model_terms": (model, model_origin) if model is not None else None,
        "effects_test_level_and_power": (
            (
                {"test_level": plan.convention.test_level, "power": plan.convention.power},
                ConventionOrigin(kind="convention", version=plan.convention_version),
            )
            if plan is not None
            else None
        ),
    }

    def entry(fit: EffectsFit | None = None, **outcome) -> ResponseEffects:
        facts: dict[FactName, JsonValue] = {**design_facts, "response_scale": scale.value}
        if fit is not None:
            facts["effect_residuals"] = {
                "degrees_of_freedom": fit.residual_df,
                "sum_of_squares": fit.residual_sum_of_squares,
            }
        return ResponseEffects(
            response_id=response.id,
            label=response.label,
            scale=scale.value,
            output_unit=output_unit(study, response.id),
            analysis_plan_revision=plan.revision if plan is not None else None,
            convention_version=plan.convention_version if plan is not None else None,
            choices=effect_choices("effects_read", effective, facts),
            inputs_digest=(
                _digest(units, factors, response.id, scale, plan)
                if units is not None and plan is not None
                else None
            ),
            exclusions=dict(design.exclusions),
            fit=fit,
            **outcome,
        )

    units = design.units
    if plan is None:
        return entry(outcome="refused", refusal=EffectsRefusal(reason="analysis_plan_missing"))
    if units is None or design.refusal is not None:
        return entry(outcome="refused", refusal=design.refusal)
    assert selection is not None
    if selection.interaction_refusal is not None:
        return entry(outcome="refused", refusal=_refusal(selection.interaction_refusal, units))
    cells = [[(run, _cell(run, response.id)) for run in unit.runs] for unit in units]
    not_current = [
        EffectsNotCurrentRun(
            run_id=run.id,
            run_name=run.name,
            freshness=cell.freshness,
            freshness_reasons=cell.freshness_reasons,
            refresh_status=cell.refresh.status if cell.refresh is not None else None,
        )
        for row in cells
        for run, cell in row
        if cell.freshness != "current"
    ]
    if not_current:
        return entry(outcome="withheld", withheld="responses_not_current", not_current=not_current)
    values = [[current_value(cell) for _, cell in row] for row in cells]
    if all(value is None for row in values for value in row):
        return entry(outcome="withheld", withheld="no_current_values")
    result = fit_effects_design(
        selection,
        values,
        scale,
        test_level=plan.convention.test_level,
        power=plan.convention.power,
        max_cells=max_cells,
    )
    if isinstance(result, Refusal):
        return entry(outcome="refused", refusal=_refusal(result, units))
    return entry(outcome="fitted", fit=_fit(result, units))


def study_effects(
    study: PreparedStudy,
    factors: Sequence[ActiveFactor],
    scales: Mapping[UUID, EffectsScale],
    plan: EffectsPlan | None,
) -> StudyEffectsRead:
    """Fit each response of a complete prepared study on its declared scale.

    Raises:
        ExperimentRefused: the cohort is incomplete, or the result exceeds the
            prepared-payload ceiling.
    """
    if not study.cohort_complete or len(study.rows) != study.totals.runs:
        raise ExperimentRefused("prepared_cohort_incomplete", RefusalKind.CONFLICT)
    design = _design(study.rows, factors)
    selection = _select_model(design, factors, plan.model) if plan is not None else None
    facts = _design_facts(study, design, factors, selection)
    min_cell_bytes = len(
        EffectsCell(
            levels=[""] * len(factors), units=1, run=True, estimate=0, low=0, high=0
        ).model_dump_json()
    )
    remaining_cells = PREPARED_BYTES // min_cell_bytes
    responses = []
    for item in study.responses:
        try:
            response = _response_effects(
                study,
                item,
                design,
                factors,
                scales[item.id],
                remaining_cells,
                plan,
                selection,
                facts,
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
