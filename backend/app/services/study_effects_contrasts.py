"""Marginal contrasts and equivalence tests from the Effects fit."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from scipy.stats import t

from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget
from app.schemas.study_effects import EffectsEquivalence, EffectsEquivalenceResult
from app.services.study_effects_design import EffectsDesign, Level
from app.services.study_effects_ols import EffectsOLS


@dataclass(frozen=True, slots=True)
class LevelMean:
    """The model's mean at one level of the block or a factor, over every other term.

    ``factor`` is ``None`` for the block.
    """

    factor: str | None
    level: Level
    estimate: float
    low: float
    high: float


@dataclass(frozen=True, slots=True)
class Effect:
    """One level's mean against the first level's: a difference, or a ratio on the log scale.

    ``factor`` is ``None`` for the block.
    """

    factor: str | None
    level: Level
    reference: Level
    estimate: float
    low: float
    high: float
    resolution_threshold: float
    detectable_effect: float
    resolved: bool


def fitted_margins(
    design: EffectsDesign, fit: EffectsOLS, power: float
) -> tuple[list[LevelMean], list[Effect]]:
    """Return pointwise margins and contrasts against each variable's first level."""
    margins, effects = [], []
    multiplier = fit.detectable_multiplier(power)
    for variable, levels in enumerate(design.variables):
        factor = design.factor(variable)
        rows = [design.row({variable: level}) for level in levels]
        for level, row in zip(levels, rows, strict=True):
            margins.append(LevelMean(factor, level, *fit.interval(row)))
        for level, row in zip(levels[1:], rows[1:], strict=True):
            contrast = row - rows[0]
            value, error = fit.estimate(contrast)
            threshold = fit.critical * error
            effects.append(
                Effect(
                    factor,
                    level,
                    levels[0],
                    *fit.interval(contrast),
                    resolution_threshold=fit.back(threshold),
                    detectable_effect=fit.back(multiplier * error),
                    resolved=abs(value) > threshold,
                )
            )
    return margins, effects


@dataclass(frozen=True, slots=True)
class EquivalenceContrast:
    """A plan target with the current name of its factor and its declaration timing."""

    target: AnalysisPlanEquivalenceTarget
    factor: str | None
    after_results: bool


def _tost(
    fit: EffectsOLS, contrast: np.ndarray, target: AnalysisPlanEquivalenceTarget
) -> EffectsEquivalenceResult:
    if target.ratio_low is not None:
        assert target.ratio_high is not None
        lower, upper = math.log(target.ratio_low), math.log(target.ratio_high)
    else:
        assert target.low is not None and target.high is not None
        lower, upper = target.low, target.high
    estimate, se = fit.estimate(contrast)
    width = float(t.isf(fit.test_level, fit.df)) * se
    low, high = estimate - width, estimate + width
    equivalent = lower < low and high < upper
    if se:
        p = float(t.cdf(max(lower - estimate, estimate - upper) / se, fit.df))
    else:
        p = 0.0 if equivalent else 0.5 if estimate in (lower, upper) else 1.0
    return EffectsEquivalenceResult(
        interval_level=1 - 2 * fit.test_level,
        estimate=fit.back(estimate),
        low=fit.back(low),
        high=fit.back(high),
        p_value=p,
        verdict="equivalent" if equivalent else "not_shown_equivalent",
    )


def judge_equivalence(
    design: EffectsDesign,
    fit: EffectsOLS,
    targets: Sequence[EquivalenceContrast],
    non_center_points: Sequence[Mapping[str, str]],
) -> list[EffectsEquivalence]:
    """Use the same marginal model rows as Effects, with each target's reference."""
    variables = {factor: i for i, factor in enumerate(design.factors, start=design.offset)}
    results = []
    for item in targets:
        result = None
        target = item.target
        if item.factor is not None:
            variable = variables[item.factor]
            endpoints = {target.level, target.reference_level}
            supported = endpoints.issubset(design.variables[variable])
            if variable in design.codes:
                supported = supported and endpoints == {
                    point[item.factor] for point in non_center_points
                }
            if supported:
                contrast = design.row({variable: target.level}) - design.row(
                    {variable: target.reference_level}
                )
                result = _tost(fit, contrast, target)
        results.append(
            EffectsEquivalence(
                target=target,
                factor=item.factor,
                after_results=item.after_results,
                result=result,
            )
        )
    return results
