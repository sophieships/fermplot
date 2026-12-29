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
from app.services.effects.fit.result import StudyEffects


def refusal_payload(refusal: Refusal, names: Mapping[str, str]) -> EffectsRefusal:
    """Serialize a model refusal with its planned unit name when available."""
    return EffectsRefusal(
        reason=refusal.reason.value,
        unit_id=refusal.unit_id,
        unit_name=names.get(refusal.unit_id) if refusal.unit_id is not None else None,
        factors=list(refusal.factors),
        levels=list(refusal.levels),
    )


def _outlier(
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


def _cells(items: tuple[CellMean, ...]) -> list[EffectsCell]:
    return [
        EffectsCell(
            levels=list(c.levels),
            units=c.units,
            run=c.run,
            estimate=c.estimate,
            low=c.low,
            high=c.high,
        )
        for c in items
    ]


def fit_payload(
    effects: StudyEffects,
    runs: Mapping[str, list[UUID]],
    names: Mapping[str, str],
    factor_units: Mapping[str, str | None],
    numeric_factor_units: dict[str, str | None],
) -> EffectsFit:
    """Serialize the fit with the planned units' run IDs, names, and measurement units."""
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
        whole_plot_error=effects.whole_plot_error,
        terms=[
            EffectsTerm(
                factors=list(t.factors),
                sum_of_squares=t.sum_of_squares,
                numerator_df=t.numerator_df,
                denominator_df=t.denominator_df,
                f_statistic=t.f_statistic,
                error_stratum=t.error_stratum,
                p_value=t.p_value,
                resolved=t.resolved,
            )
            for t in effects.terms
        ],
        omitted_interactions=list(effects.omitted_interactions),
        omitted_main_effects=list(effects.omitted_main_effects),
        omitted_squares=list(effects.omitted_squares),
        cells=_cells(effects.cells),
        interaction_means=[
            EffectsInteractionMeans(factors=list(pair), cells=_cells(cells))
            for pair, cells in effects.interaction_means.items()
        ],
        margins=[
            EffectsMargin(
                factor=m.factor, level=m.level, estimate=m.estimate, low=m.low, high=m.high
            )
            for m in effects.margins
        ],
        effects=[
            EffectsEffect(
                factor=e.factor,
                level=e.level,
                reference=e.reference,
                estimate=e.estimate,
                low=e.low,
                high=e.high,
                standard_error=e.standard_error if effects.whole_plot_error else None,
                resolution_threshold=e.resolution_threshold,
                detectable_effect=e.detectable_effect,
                resolved=e.resolved,
                adjustment=e.adjustment,
                priority=e.priority,
                best_vs_runner_up=e.best_vs_runner_up,
                best_call=e.best_call,
            )
            for e in effects.effects
        ],
        equivalence=effects.equivalence,
        units=[
            EffectsUnit(
                unit_id=u.unit_id,
                unit_name=names[u.unit_id],
                run_ids=runs[u.unit_id],
                response=u.response,
                value_count=u.value_count,
                standardised_residual=u.standardised_residual,
            )
            for u in effects.units
        ],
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
        outlier_test=_outlier(effects.outlier_test, names),
        fit_checks=effects.fit_checks,
        canonical_analysis=effects.canonical_analysis,
        warnings=effects.warnings if spread is None else [*effects.warnings, "blocks_differ"],
        collinear_factors=list(effects.collinear_factors),
        supported_region=supported_region(predictor) if predictor is not None else None,
        blocks_differ=spread,
    )
