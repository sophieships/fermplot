"""Marginal contrasts and equivalence tests from the Effects fit."""

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import combinations
from typing import NamedTuple

import numpy as np
from scipy.stats import t

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget, PrimaryQuestion
from app.schemas.study_effects import (
    EffectAdjustment,
    EffectBestCall,
    EffectPriority,
    EffectsEquivalence,
    EffectsEquivalenceResult,
)
from app.services.effects.fit.critical_values import (
    ComparisonCriticals,
    ComparisonValueCache,
    CriticalFamily,
    HsuFamilies,
)
from app.services.effects.fit.design import CellBudgetExceeded, EffectsDesign, Level
from app.services.effects.fit.margins import Margin, ranked_levels, variable_margin
from app.services.effects.fit.matrix import Refusal, RefusalReason
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.term_precision import RECHECK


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
    """A margin compared with a reference or with the best of the other margins.

    ``factor`` is ``None`` for the block.
    """

    factor: str | None
    level: Level
    reference: Level
    estimate: float
    low: float
    high: float
    resolution_threshold: float | None
    detectable_effect: float | None
    resolved: bool
    standard_error: float
    adjustment: EffectAdjustment
    priority: EffectPriority | None = None
    best_vs_runner_up: bool = False
    best_call: EffectBestCall | None = None


class _Family(NamedTuple):
    factor: str | None
    levels: tuple[Level, ...]
    control: int | None
    use_mcb: bool


@dataclass(frozen=True, slots=True)
class ComparisonPlan:
    """Declarations that set the comparison family and order for one response."""

    controls: Mapping[str, str] = field(default_factory=dict)
    objective: ResponseObjective | None = None
    primary_question: PrimaryQuestion | None = None
    has_response_limits: bool = False
    value_cache: ComparisonValueCache | None = None

    @property
    def optimizing(self) -> bool:
        return self.objective in (ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE)

    def reserve(
        self, design: EffectsDesign, remaining: int | None
    ) -> tuple[list[_Family], int | None]:
        """Charge the declared contrasts before solving for any response values.

        A further best-versus-runner-up contrast depends on the ranking and the control.
        """
        declared = []
        for variable, levels in enumerate(design.variables):
            factor = design.factor(variable)
            target = self.controls.get(factor) if factor is not None else None
            control = levels.index(target) if target in levels else None
            unrestricted = factor is not None and control is None
            use_mcb = (
                unrestricted
                and self.optimizing
                and not self.has_response_limits
                and len(levels) > 2
            )
            if remaining is not None:
                if use_mcb:
                    remaining -= len(levels)
                elif unrestricted:
                    remaining -= math.comb(len(levels), 2)
                else:
                    remaining -= len(levels) - 1
                if remaining < 0:
                    raise CellBudgetExceeded
            declared.append(_Family(factor, levels, control, use_mcb))
        return declared, remaining


def _control_correlation(fit: EffectsOLS, rows: np.ndarray, control: int) -> np.ndarray:
    contrasts = np.delete(rows - rows[control], control, axis=0) @ fit.r_inv
    norms = np.linalg.norm(contrasts, axis=1)
    nonzero = norms > 0
    standardized = contrasts[nonzero] / norms[nonzero, None]
    return standardized @ standardized.T


def _compare_with_best(
    margin: Margin,
    factor: str,
    levels: Sequence[Level],
    order: Sequence[int],
    best: int | None,
    criticals: Sequence[float],
    *,
    minimize: bool,
) -> list[Effect]:
    fit = margin.fit
    direction = -1 if minimize else 1
    indices = range(len(levels))

    def lead(level: int, other: int) -> tuple[float, float]:
        return margin.contrast(other, level) if minimize else margin.contrast(level, other)

    contrasts = [{j: lead(i, j) for j in indices if j != i} for i in indices]
    upper = [
        min(estimate + critical * se for estimate, se in pairs.values())
        for critical, pairs in zip(criticals, contrasts, strict=True)
    ]
    candidates = [i for i, bound in enumerate(upper) if bound > 0 or (bound == 0 and not fit.sd)]
    effects = []
    for i, pairs in enumerate(contrasts):
        reference = next(j for j in order if j != i)
        estimate, se = pairs[reference]
        low = min(
            (pairs[j][0] - criticals[j] * pairs[j][1] for j in candidates if j != i), default=0
        )
        low, high = min(0.0, low), max(0.0, upper[i])
        call: EffectBestCall = "could_be_best"
        if low == 0 < high:
            call = "best"
        elif low < 0 == high:
            call = "not_best"
        if minimize:
            low, high = -high, -low
        effects.append(
            Effect(
                factor,
                levels[i],
                levels[reference],
                fit.back(direction * estimate),
                fit.back(low),
                fit.back(high),
                None,
                None,
                call != "could_be_best",
                se,
                "hsu",
                priority="primary" if i == best else None,
                best_call=call,
            )
        )
    return effects


@dataclass(frozen=True, slots=True)
class _MarginComparisons:
    margin: Margin
    order: tuple[int, ...]
    best: int | None
    best_pair: tuple[int, int] | None
    control: int | None
    use_mcb: bool
    family: CriticalFamily | HsuFamilies | None


def fitted_margins(
    design: EffectsDesign,
    fit: EffectsOLS,
    power: float,
    cells: Sequence[tuple[Level, ...]],
    plan: ComparisonPlan,
    *,
    declared: Sequence[_Family],
    max_contrasts: int | None,
    contrast_fit: Callable[[str | None], EffectsOLS] | None = None,
) -> tuple[list[LevelMean], list[Effect], dict[str, str]] | Refusal:
    """Return pointwise margins and adjusted contrasts between fitted margins."""
    margins, effects = [], []
    best_levels: dict[str, str] = {}
    multipliers: dict[tuple[int, float], float] = {}
    control_first = plan.primary_question == "difference_from_control"

    def critical_values(error: EffectsOLS) -> ComparisonCriticals:
        return ComparisonCriticals(error.df, error.test_level, plan.value_cache)

    criticals_by_df = {fit.df: critical_values(fit)}
    comparisons = []

    def compare(
        level: int,
        reference: int,
        adjustment: EffectAdjustment,
        critical: float,
    ) -> Effect:
        key = (error_fit.df, critical)
        # Two strata can share degrees of freedom while only one has zero error.
        if error_fit.sd and key not in multipliers:
            multipliers[key] = error_fit.detectable_multiplier(power, critical)
        multiplier = multipliers[key] if error_fit.sd else 0.0
        estimate, error = margin.contrast(level, reference)
        width = critical * error
        low, high = estimate - width, estimate + width
        resolved = abs(estimate) > width
        if (
            adjustment == "pointwise"
            and error
            and error_fit.df % 2 == 0
            and math.isclose(abs(estimate), width, rel_tol=RECHECK)
        ):
            row = design.exact_contrast(variable, levels[level], levels[reference])
            checked = error_fit.boundary.pointwise(row, fit.test_level)
            if checked is not None:
                estimate, error, width, low, high, resolved = checked
        return Effect(
            factor,
            levels[level],
            levels[reference],
            fit.back(estimate),
            fit.back(low),
            fit.back(high),
            fit.back(width),
            fit.back(multiplier * error),
            resolved,
            error,
            adjustment,
        )

    for variable, (factor, levels, control, use_mcb) in enumerate(declared):
        error_fit = contrast_fit(factor) if contrast_fit is not None else fit
        criticals = criticals_by_df.setdefault(error_fit.df, critical_values(error_fit))
        indices = range(len(levels))
        margin = variable_margin(design, error_fit, variable)
        rows = margin.rows
        order: tuple[int, ...] = ()
        best = None
        best_pair = None
        if factor is not None and plan.optimizing:
            order = ranked_levels(margin, maximize=plan.objective == ResponseObjective.MAXIMIZE)
            observed = {cell[variable] for cell in cells}
            ranked = [i for i in order if levels[i] in observed]
            if ranked:
                best = ranked[0]
                assert (best_level := levels[best]) is not None
                best_levels[factor] = best_level
            if len(ranked) > 1:
                best_pair = (ranked[0], ranked[1])

        separate_lead = best_pair is not None and control not in best_pair
        if max_contrasts is not None and control is not None and separate_lead:
            max_contrasts -= 1
            if max_contrasts < 0:
                raise CellBudgetExceeded
        family: CriticalFamily | HsuFamilies | None = None
        if factor is not None and error_fit.sd > 0 and len(levels) > 2:
            if use_mcb:
                family = criticals.admit_hsu(
                    (_control_correlation(error_fit, rows, index) for index in indices),
                    rows @ error_fit.r_inv,
                )
                if family is None:
                    return Refusal(RefusalReason.COMPARISON_FAMILY_TOO_LARGE, factors=(factor,))
            elif control is not None:
                family = criticals.admit(
                    _control_correlation(error_fit, rows, control), one_sided=False
                )
                if family is None:
                    return Refusal(RefusalReason.COMPARISON_FAMILY_TOO_LARGE, factors=(factor,))
            if not use_mcb and (control is None or separate_lead):
                if not criticals.admit_tukey(len(levels)):
                    return Refusal(RefusalReason.COMPARISON_FAMILY_TOO_LARGE, factors=(factor,))
        comparisons.append(
            _MarginComparisons(margin, order, best, best_pair, control, use_mcb, family)
        )

    for variable, comparison in enumerate(comparisons):
        factor, levels, margin = (
            design.factor(variable),
            design.variables[variable],
            comparison.margin,
        )
        error_fit = margin.fit
        criticals = criticals_by_df[error_fit.df]
        best, best_pair, control = comparison.best, comparison.best_pair, comparison.control
        separate_lead = best_pair is not None and control not in best_pair
        margins.extend(
            LevelMean(factor, level, *fit.interval(row))
            for level, row in zip(levels, margin.rows, strict=True)
        )
        if factor is None:
            effects.extend(
                compare(level, 0, "pointwise", error_fit.critical)
                for level in range(1, len(levels))
            )
            continue
        if comparison.use_mcb:
            effects.extend(
                _compare_with_best(
                    margin,
                    factor,
                    levels,
                    comparison.order,
                    best,
                    criticals.hsu_criticals(comparison.family)
                    if isinstance(comparison.family, HsuFamilies)
                    else [0.0] * len(levels),
                    minimize=plan.objective == ResponseObjective.MINIMIZE,
                )
            )
            continue

        adjusted = error_fit.sd > 0 and len(levels) > 2
        all_pairs_adjustment: EffectAdjustment = "tukey_kramer" if adjusted else "pointwise"
        tukey = error_fit.critical
        if adjusted and (control is None or separate_lead):
            tukey = criticals.tukey_critical(len(levels))
        if control is not None:
            control_adjustment: EffectAdjustment = "dunnett" if adjusted else "pointwise"
            critical = error_fit.critical
            if adjusted:
                family = comparison.family
                assert isinstance(family, tuple)
                critical = criticals.critical(family)
            controls = [
                compare(level, control, control_adjustment, critical)
                for level in range(len(levels))
                if level != control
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
                    lead = compare(winner, runner_up, all_pairs_adjustment, tukey)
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
            for reference, level in combinations(range(len(levels)), 2):
                if reference == best:
                    level, reference = reference, level
                effect = compare(level, reference, all_pairs_adjustment, tukey)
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
    fit: EffectsOLS, estimate: float, se: float, target: AnalysisPlanEquivalenceTarget
) -> EffectsEquivalenceResult:
    if target.ratio_low is not None:
        assert target.ratio_high is not None
        lower, upper = math.log(target.ratio_low), math.log(target.ratio_high)
    else:
        assert target.low is not None and target.high is not None
        lower, upper = target.low, target.high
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
    contrast_fit: Callable[[str | None], EffectsOLS] | None = None,
) -> list[EffectsEquivalence]:
    """Use the same marginal model rows as Effects, with each target's reference."""
    variables = {factor: i for i, factor in enumerate(design.factors, start=design.offset)}
    results = []
    for item in targets:
        result = None
        target = item.target
        if item.factor is not None and item.factor in variables:
            variable = variables[item.factor]
            endpoints = {target.level, target.reference_level}
            supported = endpoints.issubset(design.variables[variable])
            if variable in design.codes:
                supported = supported and endpoints == {
                    point[item.factor] for point in non_center_points
                }
            if supported:
                error_fit = contrast_fit(item.factor) if contrast_fit is not None else fit
                levels = design.variables[variable]
                margin = variable_margin(design, error_fit, variable)
                result = _tost(
                    error_fit,
                    *margin.contrast(
                        levels.index(target.level), levels.index(target.reference_level)
                    ),
                    target,
                )
        results.append(
            EffectsEquivalence(
                target=target,
                factor=item.factor,
                after_results=item.after_results,
                result=result,
            )
        )
    return results
