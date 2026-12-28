"""Serialize the model's Effects fit for the experiment read."""

from collections.abc import Mapping
from uuid import UUID

from app.schemas.study_effects import (
    EffectsCell,
    EffectsEffect,
    EffectsFit,
    EffectsInteractionMeans,
    EffectsLeftOut,
    EffectsMargin,
    EffectsNumericCoding,
    EffectsRefusal,
    EffectsUnit,
)
from app.schemas.study_effects_anova import EffectsTerm
from app.schemas.study_effects_outliers import EffectsOutlierTest, EffectsOutlierUnavailable
from app.services.effects.fit.candidates import block_spread_payload, supported_region
from app.services.effects.fit.cell_means import CellMean
from app.services.effects.fit.matrix import Refusal
from app.services.effects.fit.outliers import OutlierTest, OutlierUnavailableReason
from app.services.effects.fit.result import StudyEffects, UnitFit


def refusal_payload(refusal: Refusal, names: Mapping[str, str]) -> EffectsRefusal:
    """Serialize a model refusal with its planned unit name when available."""
    return EffectsRefusal(
        reason=refusal.reason.value,
        unit_id=refusal.unit_id,
        unit_name=names.get(refusal.unit_id) if refusal.unit_id is not None else None,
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
        level_sensitive=test.level_sensitive,
    )


def _cell_payload(cell: CellMean) -> EffectsCell:
    return EffectsCell(
        levels=list(cell.levels),
        units=cell.units,
        run=cell.run,
        estimate=cell.estimate,
        low=cell.low,
        high=cell.high,
    )


def fit_payload(
    effects: StudyEffects,
    runs: Mapping[str, list[UUID]],
    names: Mapping[str, str],
    factor_units: Mapping[str, str | None],
    numeric_factor_units: dict[str, str | None],
) -> EffectsFit:
    """Serialize the fit with the planned units' run IDs, names, and measurement units."""

    def unit(fitted: UnitFit) -> EffectsUnit:
        return EffectsUnit(
            unit_id=fitted.unit_id,
            unit_name=names[fitted.unit_id],
            run_ids=runs[fitted.unit_id],
            response=fitted.response,
            value_count=fitted.value_count,
            standardised_residual=fitted.standardised_residual,
        )

    predictor = effects.predictor
    spread = block_spread_payload(predictor) if predictor is not None else None
    return EffectsFit(
        model_version=effects.model_version,
        model=effects.model,
        scale=effects.scale.value,
        comparison_family="by_factor",
        best_levels=effects.best_levels,
        ranking_limits=effects.ranking_limits,
        test_level=effects.test_level,
        power=effects.power,
        screening=effects.screening,
        factors=list(effects.factors),
        setting_factors=(
            list(effects.setting_factors) if effects.setting_factors != effects.factors else []
        ),
        factor_coding={
            name: coding.model_copy(update={"unit": factor_units[name]})
            if isinstance(coding, EffectsNumericCoding)
            else coding
            for name, coding in effects.factor_coding.items()
        },
        numeric_factor_units=numeric_factor_units,
        design_points=list(effects.design_points),
        residual_sd=effects.residual_sd,
        residual_df=effects.residual_df,
        residual_sum_of_squares=effects.residual_sum_of_squares,
        residual_level_sensitive=effects.level_sensitivity.residual,
        level_sensitivity_checked=(
            effects.level_sensitivity.checked if effects.whole_plot_error is None else None
        ),
        whole_plot_error=effects.whole_plot_error,
        terms=[
            EffectsTerm(
                factors=list(term.factors),
                sum_of_squares=term.sum_of_squares,
                numerator_df=term.numerator_df,
                denominator_df=term.denominator_df,
                f_statistic=None if term.exact else term.f_statistic,
                error_stratum=term.error_stratum,
                p_value=term.p_value,
                resolved=term.resolved,
                level_sensitive=term.factors in effects.level_sensitivity.terms,
            )
            for term in effects.terms
        ],
        omitted_interactions=list(effects.omitted_interactions),
        omitted_main_effects=list(effects.omitted_main_effects),
        omitted_squares=list(effects.omitted_squares),
        cells=[_cell_payload(cell) for cell in effects.cells],
        interaction_means=[
            EffectsInteractionMeans(
                factors=list(pair), cells=[_cell_payload(cell) for cell in cells]
            )
            for pair, cells in effects.interaction_means.items()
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
                standard_error=effect.standard_error if effects.whole_plot_error else None,
                resolution_threshold=effect.resolution_threshold,
                detectable_effect=effect.detectable_effect,
                resolved=effect.resolved,
                adjustment=effect.adjustment,
                priority=effect.priority,
                best_vs_runner_up=effect.best_vs_runner_up,
                best_call=effect.best_call,
            )
            for effect in effects.effects
        ],
        equivalence=effects.equivalence,
        units=[unit(fitted) for fitted in effects.units],
        left_out=[
            EffectsLeftOut(
                unit_id=left.unit_id,
                unit_name=names[left.unit_id],
                run_ids=runs[left.unit_id],
                reason=left.reason.value,
            )
            for left in effects.left_out
            if runs[left.unit_id]
        ],
        outlier_test=_outlier_payload(effects.outlier_test, names),
        fit_checks=effects.fit_checks,
        canonical_analysis=effects.canonical_analysis,
        warnings=effects.warnings if spread is None else [*effects.warnings, "blocks_differ"],
        supported_region=supported_region(predictor) if predictor is not None else None,
        blocks_differ=spread,
    )
