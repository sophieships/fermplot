"""Compare fitted marginal changes against declared bounds on both scales."""

import math
from collections.abc import Callable, Mapping, Sequence

from scipy import stats

from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget
from app.schemas.study_effects import EffectsEquivalence, EffectsEquivalenceResult
from app.services.effects.fit.contrasts import EquivalenceContrast, variable_margin
from app.services.effects.fit.design import EffectsDesign
from app.services.effects.fit.ols import EffectsOLS


def _tost(
    fit: EffectsOLS,
    target: AnalysisPlanEquivalenceTarget,
    design: EffectsDesign,
    variable: int,
) -> EffectsEquivalenceResult | None:
    if fit.zero_variance:
        return None
    if target.ratio_low is not None:
        assert target.ratio_high is not None
        margins = target.ratio_low, target.ratio_high
        lower, upper = map(math.log, margins)
    else:
        assert target.low is not None and target.high is not None
        lower, upper = margins = target.low, target.high
    levels = design.variables[variable]
    pair = levels.index(target.level), levels.index(target.reference_level)
    estimate, se = variable_margin(design, fit, variable).contrast(*pair)
    if not se:
        return None
    p_low = float(stats.t.sf((estimate - lower) / se, fit.df))
    p_high = float(stats.t.sf((upper - estimate) / se, fit.df))
    p = max(p_low, p_high)
    half_width = float(stats.t.isf(fit.test_level, fit.df)) * se
    change = fit.back(estimate)
    low_bound = fit.back(estimate - half_width)
    high_bound = fit.back(estimate + half_width)
    if not all(map(math.isfinite, (change, low_bound, high_bound))):
        raise OverflowError("equivalence interval exceeds the reported scale")
    equivalent = p < fit.test_level and margins[0] < low_bound and high_bound < margins[1]
    return EffectsEquivalenceResult(
        interval_level=1 - 2 * fit.test_level,
        estimate=change,
        low=low_bound,
        high=high_bound,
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
                result = _tost(error_fit, target, design, variable)
        results.append(
            EffectsEquivalence(
                target=target,
                factor=item.factor,
                after_results=item.after_results,
                result=result,
            )
        )
    return results
