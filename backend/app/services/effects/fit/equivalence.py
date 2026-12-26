"""Compare fitted marginal changes against declared bounds on both scales."""

import math
from collections.abc import Callable, Mapping, Sequence

from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget
from app.schemas.study_effects import EffectsEquivalence, EffectsEquivalenceResult
from app.services.effects.fit.contrasts import EquivalenceContrast
from app.services.effects.fit.design import EffectsDesign
from app.services.effects.fit.margins import variable_margin
from app.services.effects.fit.ols import EffectsOLS


def _tost(
    fit: EffectsOLS,
    target: AnalysisPlanEquivalenceTarget,
    design: EffectsDesign,
    variable: int,
) -> EffectsEquivalenceResult | None:
    if target.ratio_low is not None:
        assert target.ratio_high is not None
        margins = target.ratio_low, target.ratio_high
        lower, upper = map(math.log, margins)
    else:
        assert target.low is not None and target.high is not None
        lower, upper = margins = target.low, target.high
    levels = design.variables[variable]
    pair = levels.index(target.level), levels.index(target.reference_level)
    margin = variable_margin(design, fit, variable)
    estimate, se = margin.contrast(*pair)
    if not se:
        change = fit.back(estimate)
        ends = change, change
        equivalent = lower < estimate < upper and margins[0] < change < margins[1]
        p = 0.0 if equivalent else 0.5 if estimate in (lower, upper) or change in margins else 1.0
    else:
        checked = fit.boundary.equivalence(
            design.exact_contrast(variable, target.level, target.reference_level),
            fit.test_level,
            margins,
            log_scale=fit.log_scale,
        )
        if checked is None:
            return None
        change, *ends, p, inside = checked
        if not all(map(math.isfinite, (change, *ends))):
            raise OverflowError("equivalence interval exceeds the reported scale")
        # Converting a log endpoint back to a ratio can round it onto its bound.
        equivalent = inside and margins[0] < ends[0] and ends[1] < margins[1]
    return EffectsEquivalenceResult(
        interval_level=1 - 2 * fit.test_level,
        estimate=change,
        low=ends[0],
        high=ends[1],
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
