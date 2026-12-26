"""Compare fitted marginal changes against declared bounds on both scales."""

import math
from collections.abc import Callable, Mapping, Sequence

import numpy as np

from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget
from app.schemas.study_effects import EffectsEquivalence, EffectsEquivalenceResult
from app.services.effects.fit.contrasts import EquivalenceContrast
from app.services.effects.fit.design import EffectsDesign
from app.services.effects.fit.margins import variable_margin
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.recorded import RepresentedFit


def _zero_change(
    fit: EffectsOLS,
    design: EffectsDesign,
    variable: int,
    target: AnalysisPlanEquivalenceTarget,
    exact: RepresentedFit,
    contrast: np.ndarray,
    estimate: float,
    bounds: tuple[float, float],
) -> tuple[float, float, float | None] | None:
    """Return the analysis change, reported change and any exact recorded check."""
    left = exact.marginal(design, {variable: target.level}, tested=True)
    right = exact.marginal(design, {variable: target.reference_level}, tested=True)
    if left is None or right is None:
        # Corrections to nearly canceled groups can exceed one step at the mean.
        corrections = [
            float(u - v) for u, v in zip(exact.means.resolved, exact.means.represented, strict=True)
        ]
        sensitivity = float(np.linalg.norm(fit.r_inv.T @ contrast))
        guard = fit.comparison_guard(contrast) + sensitivity * math.hypot(*corrections)
        if not min(abs(estimate - endpoint) for endpoint in bounds) > guard:
            return None
        reported = fit.back(estimate)
        return estimate, reported, None
    value = left[0] - right[0]
    return float(value), exact.rounded(value), exact.rounded(left[1] - right[1])


def _tost(
    full: EffectsOLS,
    fit: EffectsOLS,
    target: AnalysisPlanEquivalenceTarget,
    design: EffectsDesign,
    variable: int,
    exact: RepresentedFit,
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
    margin = variable_margin(design, full, fit, variable)
    contrast = margin.rows[pair[0]] - margin.rows[pair[1]]
    estimate, se = margin.contrast(*pair)
    if not se:
        point = _zero_change(
            fit, design, variable, target, exact, contrast, estimate, (lower, upper)
        )
        if point is None:
            return None
        value, change, recorded = point
        ends = (change, change)
        shown_inside = margins[0] < change < margins[1]
        # Binary64 puts 7.1 − 7.0 just inside a 0.1 margin and 3.1 − 3.0 just outside it.
        if recorded is None:
            if change in margins or (lower < value < upper) != shown_inside:
                return None
            contact = False
        else:
            first, last = sorted((change, recorded))
            contact = any(first <= bound <= last for bound in margins)
        equivalent = shown_inside and not contact
        p = 0.5 if contact else 0.0 if equivalent else 1.0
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
        if estimate == 0 and ends[0] <= fit.back(0.0) <= ends[1]:
            change = fit.back(0.0)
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
    exact: RepresentedFit,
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
                result = _tost(fit, error_fit, target, design, variable, exact)
        results.append(
            EffectsEquivalence(
                target=target,
                factor=item.factor,
                after_results=item.after_results,
                result=result,
            )
        )
    return results
