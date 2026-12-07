"""Marginal contrasts and equivalence tests from the Effects fit."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import combinations

import numpy as np
from scipy.optimize import brentq
from scipy.stats import multivariate_t, studentized_range, t

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget, PrimaryQuestion
from app.schemas.study_effects import (
    EffectAdjustment,
    EffectPriority,
    EffectsEquivalence,
    EffectsEquivalenceResult,
)
from app.services.study_effects_design import CellBudgetExceeded, EffectsDesign, Level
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
    """A contrast of two margins: a difference, or a ratio on the log scale.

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
    standard_error: float
    adjustment: EffectAdjustment
    priority: EffectPriority | None = None
    best_vs_runner_up: bool = False


@dataclass(frozen=True, slots=True)
class ComparisonPlan:
    """Declared controls and the question that sets comparison order for one response."""

    controls: Mapping[str, str] = field(default_factory=dict)
    objective: ResponseObjective | None = None
    primary_question: PrimaryQuestion | None = None


@lru_cache(maxsize=256)
def _tukey_critical(count: int, df: int, test_level: float) -> float:
    return float(studentized_range.ppf(1 - test_level, count, df)) / math.sqrt(2)


@lru_cache(maxsize=256)
def _dunnett_critical(correlation: tuple[tuple[float, ...], ...], df: int, alpha: float) -> float:
    size = len(correlation)
    target = 1 - alpha
    shape = np.asarray(correlation)
    if np.allclose(np.abs(shape), 1, rtol=0, atol=1e-12):
        return float(t.isf(alpha / 2, df))

    def difference(critical: float) -> float:
        return (
            float(
                multivariate_t.cdf(
                    np.full(size, critical),
                    shape=shape,
                    df=df,
                    allow_singular=True,
                    lower_limit=np.full(size, -critical),
                    maxpts=50_000,
                    random_state=0,
                )
            )
            - target
        )

    return brentq(difference, 0, float(t.isf(alpha / (2 * size), df)), xtol=1e-6)


def _control_critical(fit: EffectsOLS, rows: np.ndarray, control: int) -> float:
    contrasts = np.delete(rows - rows[control], control, axis=0) @ fit.r_inv
    standardized = contrasts / np.linalg.norm(contrasts, axis=1, keepdims=True)
    correlation = tuple(map(tuple, np.round(standardized @ standardized.T, 14)))
    return _dunnett_critical(correlation, fit.df, fit.test_level)


def fitted_margins(
    design: EffectsDesign,
    fit: EffectsOLS,
    power: float,
    cells: Sequence[tuple[Level, ...]],
    plan: ComparisonPlan,
    *,
    max_contrasts: int | None,
) -> tuple[list[LevelMean], list[Effect], dict[str, str]]:
    """Return pointwise margins and adjusted contrasts between fitted margins."""
    margins, effects = [], []
    best_levels: dict[str, str] = {}
    multipliers: dict[float, float] = {}
    control_first = plan.primary_question == "difference_from_control"

    def compare(
        factor: str | None,
        level: tuple[Level, np.ndarray],
        reference: tuple[Level, np.ndarray],
        adjustment: EffectAdjustment,
        critical: float,
    ) -> Effect:
        if critical not in multipliers:
            multipliers[critical] = fit.detectable_multiplier(power, critical) if fit.sd else 0.0
        estimate, error = fit.estimate(level[1] - reference[1])
        width = critical * error
        return Effect(
            factor,
            level[0],
            reference[0],
            fit.back(estimate),
            fit.back(estimate - width),
            fit.back(estimate + width),
            fit.back(width),
            fit.back(multipliers[critical] * error),
            abs(estimate) > width,
            error,
            adjustment,
        )

    for variable, levels in enumerate(design.variables):
        factor = design.factor(variable)
        rows = np.array([design.row({variable: level}) for level in levels])
        points = list(zip(levels, rows, strict=True))
        indices = range(len(levels))
        best = None
        best_pair = None
        if factor is not None and plan.objective in (
            ResponseObjective.MAXIMIZE,
            ResponseObjective.MINIMIZE,
        ):
            observed = {cell[variable] for cell in cells}
            ranked = sorted(
                (i for i in indices if levels[i] in observed),
                key=lambda i: float(rows[i] @ fit.beta),
                reverse=plan.objective is ResponseObjective.MAXIMIZE,
            )
            if ranked:
                best = ranked[0]
                assert (best_level := levels[best]) is not None
                best_levels[factor] = best_level
            if len(ranked) > 1:
                best_pair = (ranked[0], ranked[1])

        control_level = plan.controls.get(factor) if factor is not None else None
        control = levels.index(control_level) if control_level in levels else None
        separate_lead = best_pair is not None and control not in best_pair
        if max_contrasts is not None:
            max_contrasts -= (
                math.comb(len(levels), 2)
                if factor is not None and control is None
                else len(levels) - 1 + int(separate_lead)
            )
            if max_contrasts < 0:
                raise CellBudgetExceeded
        margins.extend(LevelMean(factor, level, *fit.interval(row)) for level, row in points)
        if factor is None:
            effects.extend(
                compare(None, point, points[0], "pointwise", fit.critical) for point in points[1:]
            )
            continue

        adjusted = fit.sd > 0 and len(levels) > 2
        all_pairs_adjustment: EffectAdjustment = "tukey_kramer" if adjusted else "pointwise"
        tukey = fit.critical
        if adjusted and (control is None or separate_lead):
            tukey = _tukey_critical(len(levels), fit.df, fit.test_level)
        if control is not None:
            control_adjustment: EffectAdjustment = "dunnett" if adjusted else "pointwise"
            critical = _control_critical(fit, rows, control) if adjusted else fit.critical
            controls = [
                compare(factor, point, points[control], control_adjustment, critical)
                for i, point in enumerate(points)
                if i != control
            ]
            if best_pair is not None:
                winner, runner_up = best_pair
                challenger = levels[runner_up if winner == control else winner]
                controls.sort(key=lambda effect: effect.level != challenger)
                controls[0] = replace(
                    controls[0],
                    priority="primary" if not separate_lead or control_first else "secondary",
                    best_vs_runner_up=not separate_lead,
                )
                if separate_lead:
                    lead = compare(
                        factor, points[winner], points[runner_up], all_pairs_adjustment, tukey
                    )
                    effects.append(
                        replace(
                            lead,
                            priority="secondary" if control_first else "primary",
                            best_vs_runner_up=True,
                        )
                    )
            elif control_first:
                controls[0] = replace(controls[0], priority="primary")
            effects.extend(controls)
        else:
            for reference, level in combinations(indices, 2):
                if reference == best:
                    level, reference = reference, level
                effect = compare(
                    factor, points[level], points[reference], all_pairs_adjustment, tukey
                )
                if (level, reference) == best_pair:
                    effect = replace(effect, priority="primary", best_vs_runner_up=True)
                effects.append(effect)
    effects.sort(key=lambda effect: (effect.priority is None, effect.priority == "secondary"))
    return margins, effects, best_levels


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
