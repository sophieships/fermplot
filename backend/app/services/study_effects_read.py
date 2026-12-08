"""Fit current responses of a prepared study under its analysis plan."""

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from pydantic import JsonValue

from app.core.analysis_choice_types import FactName
from app.core.analysis_choices import ChoiceKey
from app.core.choice_records import EffectiveChoice, choice_record, effect_choices
from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.study_levels import FactorCoding, ordered_study_levels
from app.core.study_limits import PREPARED_BYTES
from app.kernel.refusals import RefusalKind
from app.schemas.analysis_choice_records import ConventionOrigin, PersonOrigin
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.analysis_plans import (
    AnalysisPlanEquivalenceTarget,
    AnalysisPlanResponseLimit,
    EffectsModel,
    PrimaryQuestion,
)
from app.schemas.prepared_study import (
    PreparedResponse,
    PreparedStudy,
    PreparedUnit,
)
from app.schemas.study_effects import (
    EffectsCell,
    EffectsFit,
    EffectsNotCurrentRun,
    EffectsRefusal,
    ResponseEffects,
    StudyEffectsRead,
)
from app.schemas.study_effects_screening import EffectsScreeningFit
from app.services.experiment_refusals import ExperimentRefused
from app.services.prepared_matrix_values import (
    cell_inputs,
    current_censoring,
    current_value,
    response_cell,
)
from app.services.study_effects import (
    STUDY_MODEL_VERSION,
    Scale,
    StudyEffectsDesign,
    StudyUnit,
    fit_effects_design,
)
from app.services.study_effects_candidates import report_candidates
from app.services.study_effects_confirmations import confirmation_inputs, report_confirmations
from app.services.study_effects_contrasts import ComparisonPlan, EquivalenceContrast
from app.services.study_effects_critical_values import ComparisonValueCache
from app.services.study_effects_design import CellBudgetExceeded
from app.services.study_effects_matrix import Refusal
from app.services.study_effects_payload import fit_payload, refusal_payload
from app.services.study_effects_predictions import EffectsPredictor
from app.services.study_effects_prepared_design import (
    ActiveFactor,
    EffectsDesignUnit,
    PreparedEffectsDesign,
    prepare_effects_design,
    select_effects_model,
    unexecuted_cell,
)
from app.services.study_summary import output_unit


@dataclass(frozen=True, slots=True)
class EffectsPlan:
    """The current plan revision and its pinned convention."""

    revision: int
    convention_version: int
    convention: AnalysisConventionsV1
    model: EffectsModel | None = None
    model_origin: PersonOrigin | None = None
    factor_codings: Mapping[UUID, tuple[FactorCoding, PersonOrigin]] = field(default_factory=dict)
    equivalence_targets: tuple[tuple[AnalysisPlanEquivalenceTarget, bool], ...] = ()
    primary_question: PrimaryQuestion | None = None
    response_limits: Mapping[UUID, AnalysisPlanResponseLimit] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EffectsScale:
    """A response's immutable scale and the origin of a log-scale choice."""

    scale: Scale
    origin: PersonOrigin | None = None


def _digest(
    design: PreparedEffectsDesign,
    units: list[EffectsDesignUnit],
    factors: Sequence[ActiveFactor],
    response: PreparedResponse,
    scale: Scale,
    plan: EffectsPlan,
    controls: Mapping[str, str],
) -> str:
    return canonical_digest(
        {
            "model_version": STUDY_MODEL_VERSION,
            "analysis_plan_revision": plan.revision,
            "convention_version": plan.convention_version,
            "response_objective": response.objective,
            "control_levels": dict(controls),
            "scale": scale.value,
            "design_shape": {
                "response_surface": design.shape.response_surface,
                "definitive_screening": design.shape.definitive_screening,
            },
            "factors": [
                {
                    "id": factor.id,
                    "version": factor.version,
                    "unit": design.factor_units.get(factor.name),
                    "numeric": factor.name in design.numeric_factors,
                    "factorial_levels": design.shape.factorial_levels.get(factor.name),
                }
                for factor in factors
            ],
            "units": [
                {
                    "id": unit.unit_id,
                    "block": unit.block,
                    "replicates_declared": unit.declared,
                    "center": unit.center,
                    "levels": {
                        str(factor.id): level
                        for factor, level in zip(factors, unit.levels, strict=True)
                    },
                    "cells": {
                        str(run.id): cell_inputs(response_cell(run, response.id))
                        for run in unit.runs
                    },
                }
                for unit in units
            ],
            "validation": {
                "runs": confirmation_inputs(design.validation, response.id),
                "fitted_preparations": sorted(
                    {unit.replicate_group for unit in units if unit.replicate_group is not None}
                ),
            }
            if design.validation
            else None,
        },
        ARTIFACT_V1,
    )


def _design_facts(
    study: PreparedStudy,
    design: PreparedEffectsDesign,
    factors: Sequence[ActiveFactor],
    selection: StudyEffectsDesign | None,
) -> dict[FactName, JsonValue]:
    facts: dict[FactName, JsonValue] = {
        "factor_kinds": {factor.name: factor.kind for factor in factors},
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
    design: PreparedEffectsDesign,
    factors: Sequence[ActiveFactor],
    response_scale: EffectsScale,
    max_cells: int,
    comparison_values: ComparisonValueCache,
    plan: EffectsPlan | None,
    selection: StudyEffectsDesign | None,
    design_facts: Mapping[FactName, JsonValue],
    controls: Mapping[str, str],
    predictors: dict[UUID, EffectsPredictor],
) -> ResponseEffects:
    scale = response_scale.scale
    requested_model = plan.model if plan is not None else None
    model = requested_model or (selection.model if selection is not None else None)
    model_origin = plan.model_origin if plan is not None else None
    authored = plan.factor_codings if plan is not None else {}
    default_coding: dict[str, JsonValue] = {}
    chosen_coding: dict[PersonOrigin, dict[str, JsonValue]] = {}
    for factor in factors:
        if (chosen := authored.get(factor.id)) is not None:
            coding, origin = chosen
            chosen_coding.setdefault(origin, {})[factor.name] = (
                "numeric" if coding == "number" else "categorical"
            )
        elif design.units is not None:
            default_coding[factor.name] = (
                "numeric" if factor.name in design.numeric_factors else "categorical"
            )
    effective: dict[ChoiceKey, EffectiveChoice | None] = {
        "analysis_scale": (scale.value, response_scale.origin),
        "effects_factor_coding": (
            (default_coding, None)
            if default_coding or (design.units is not None and not factors)
            else None
        ),
        "effects_model_terms": (model, model_origin) if model is not None else None,
        "effects_lenth_screening": None,
        "effects_supported_region": None,
        "effects_prediction_interval": None,
        "effects_optimum_search": None,
        "effects_limit_verdict": None,
        "effects_test_level_and_power": (
            (
                {"test_level": plan.convention.test_level, "power": plan.convention.power},
                ConventionOrigin(kind="convention", version=plan.convention_version),
            )
            if plan is not None
            else None
        ),
    }

    exclusions = dict(design.exclusions)

    def entry(fit: EffectsFit | EffectsScreeningFit | None = None, **outcome) -> ResponseEffects:
        facts: dict[FactName, JsonValue] = {**design_facts, "response_scale": scale.value}
        if isinstance(fit, EffectsFit):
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
            choices=[
                *effect_choices("effects_read", effective, facts),
                *(
                    choice_record("effects_factor_coding", value, origin)
                    for origin, value in chosen_coding.items()
                ),
            ],
            inputs_digest=(
                _digest(
                    design,
                    units,
                    factors,
                    response,
                    scale,
                    plan,
                    controls,
                )
                if units is not None and plan is not None
                else None
            ),
            exclusions=exclusions,
            fit=fit,
            **outcome,
        )

    units = design.units
    if plan is None:
        return entry(outcome="refused", refusal=EffectsRefusal(reason="analysis_plan_missing"))
    if units is None or design.refusal is not None:
        return entry(outcome="refused", refusal=design.refusal)
    assert selection is not None
    names = {unit.unit_id: unit.name for unit in units}
    if selection.interaction_refusal is not None and all(unit.runs for unit in units):
        return entry(
            outcome="refused", refusal=refusal_payload(selection.interaction_refusal, names)
        )
    cells = [[(run, response_cell(run, response.id)) for run in unit.runs] for unit in units]
    censored = sum(any(current_censoring(cell) for _, cell in row) for row in cells)
    if censored:
        exclusions["censored_response"] = censored
        return entry(outcome="withheld", withheld="censored_response")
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
    if (empty := unexecuted_cell(units, factors, values)) is not None:
        return entry(outcome="refused", refusal=empty)
    numeric = {factor.name for factor in factors if factor.kind == "numeric"}
    factor_names = {factor.id: factor.name for factor in factors}
    result = fit_effects_design(
        selection,
        values,
        scale,
        test_level=plan.convention.test_level,
        power=plan.convention.power,
        max_cells=max_cells,
        declared_numeric=numeric,
        comparisons=ComparisonPlan(
            controls,
            response.objective,
            plan.primary_question,
            has_response_limits=response.id in plan.response_limits,
            value_cache=comparison_values,
        ),
        equivalence=[
            EquivalenceContrast(target, factor_names.get(target.factor_id), after_results)
            for target, after_results in plan.equivalence_targets
            if target.response_id == response.id
        ],
    )
    if isinstance(result, Refusal):
        return entry(outcome="refused", refusal=refusal_payload(result, names))
    effective["effects_model_terms"] = (result.model, model_origin)
    if isinstance(result, EffectsScreeningFit):
        assert effective["effects_test_level_and_power"] is not None
        _, origin = effective["effects_test_level_and_power"]
        effective.update(
            {
                "effects_test_level_and_power": ({"test_level": result.test_level}, origin),
                "effects_comparison_family": None,
                "effects_equivalence_interval": None,
                "effects_lack_of_fit": None,
                "effects_lenth_screening": ("Lenth’s method", None),
                "effects_outlier_test": None,
            }
        )
        return entry(outcome="fitted", fit=result)
    predictors[response.id] = result.predictor
    effective["effects_supported_region"] = ("Fitted ranges and leverage", None)
    fit = fit_payload(
        result,
        {unit.unit_id: [run.id for run in unit.runs] for unit in units},
        names,
        design.factor_units,
        {factor: design.factor_units[factor] for factor in result.factors if factor in numeric},
    )
    return entry(outcome="fitted", fit=fit)


def study_effects(
    study: PreparedStudy,
    factors: Sequence[ActiveFactor],
    scales: Mapping[UUID, EffectsScale],
    plan: EffectsPlan | None,
    *,
    planned_units: Sequence[StudyUnit] | None = None,
    unexecuted_units: Sequence[PreparedUnit] = (),
    unit_symbols: Mapping[UUID, str] | None = None,
    control_levels: Mapping[UUID, str] | None = None,
    response_ids: Collection[UUID] | None = None,
) -> tuple[StudyEffectsRead, dict[UUID, EffectsPredictor], frozenset[UUID]]:
    """Return the Effects read, available predictors and runs used by the requested fits.

    Raises:
        ExperimentRefused: the cohort is incomplete, or the result exceeds the
            prepared-payload ceiling.
    """
    if not study.cohort_complete or len(study.rows) != study.totals.runs:
        raise ExperimentRefused("prepared_cohort_incomplete", RefusalKind.CONFLICT)
    model = plan.model if plan is not None else None
    codings = (
        {factor: choice[0] for factor, choice in plan.factor_codings.items()}
        if plan is not None
        else {}
    )
    design = prepare_effects_design(
        study.rows,
        factors,
        unit_symbols or {},
        model,
        codings,
        planned_units=planned_units,
        unexecuted_units=unexecuted_units,
    )
    selection = select_effects_model(design, factors, model) if plan is not None else None
    facts = _design_facts(study, design, factors, selection)
    controls = {
        factor.name: control_levels[factor.id]
        for factor in factors
        if control_levels is not None and factor.id in control_levels
    }
    facts["control_levels"] = dict(controls)
    min_cell_bytes = len(
        EffectsCell(
            levels=[],
            units=1,
            run=True,
            estimate=0,
            low=0,
            high=0,
        ).model_dump_json()
    )
    remaining_cells = PREPARED_BYTES // min_cell_bytes
    comparison_values: ComparisonValueCache = {}
    responses = {}
    predictors: dict[UUID, EffectsPredictor] = {}
    for item in study.responses:
        try:
            response = _response_effects(
                study,
                item,
                design,
                factors,
                scales[item.id],
                remaining_cells,
                comparison_values,
                plan,
                selection,
                facts,
                controls,
                predictors,
            )
        except CellBudgetExceeded as exc:
            raise ExperimentRefused("prepared_payload_too_large", RefusalKind.TOO_LARGE) from exc
        responses[item.id] = response
        if isinstance(response.fit, EffectsFit):
            remaining_cells -= (
                len(response.fit.cells)
                + len(response.fit.effects)
                + sum(len(pair.cells) for pair in response.fit.interaction_means)
            )
        elif isinstance(response.fit, EffectsScreeningFit):
            remaining_cells -= len(response.fit.effects)
    if plan is not None:
        digests = {
            str(item.id): responses[item.id].inputs_digest
            for item in study.responses
            if item.id in plan.response_limits
        }
        for item in study.responses:
            if response_ids is not None and item.id not in response_ids:
                continue
            response = responses[item.id]
            report_candidates(response, item.objective, responses, predictors, plan.response_limits)
            if design.validation and isinstance(response.fit, EffectsFit):
                report_confirmations(
                    response,
                    predictors[item.id],
                    design,
                    plan.response_limits.get(item.id),
                )
            dependencies = {key: value for key, value in digests.items() if key != str(item.id)}
            if dependencies and isinstance(response.fit, EffectsFit) and response.fit.candidates:
                digest = canonical_digest(
                    {"response": response.inputs_digest, "limits": dependencies}, ARTIFACT_V1
                )
                responses[item.id] = response.model_copy(update={"inputs_digest": digest})
    requested = [
        response
        for identity, response in responses.items()
        if response_ids is None or identity in response_ids
    ]
    consumed_runs: set[UUID] = set()
    if any(item.inputs_digest is not None for item in requested):
        consumed_runs.update(run.id for unit in design.units or () for run in unit.runs)
        consumed_runs.update(
            run.run_id
            for item in requested
            if isinstance(item.fit, EffectsFit)
            for group in item.fit.confirmations
            for run in group.runs
        )
    result = StudyEffectsRead(
        experiment_id=study.experiment_id,
        record_revision=study.record_revision,
        context_revision=study.context_revision,
        model_version=STUDY_MODEL_VERSION,
        active_responses=study.totals.active_responses,
        factor_ids={factor.name: factor.id for factor in factors},
        responses=requested,
    )
    if len(result.model_dump_json().encode()) > PREPARED_BYTES:
        raise ExperimentRefused("prepared_payload_too_large", RefusalKind.TOO_LARGE)
    return result, predictors, frozenset(consumed_runs)
