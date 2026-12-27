"""Search the supported region of fitted quadratic Effects responses."""

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from typing import Literal, TypedDict

import numpy as np
from scipy.optimize import minimize

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit, EffectsModel
from app.schemas.study_effects import EffectLimitVerdict, EffectsNumericCoding
from app.services.effects.fit.canonical import (
    is_ridge,
    quadratic_coefficients,
    stationary_point,
    surface_coefficients,
    surface_scale,
)
from app.services.effects.fit.design import EffectsDesign, Level, coded_value, natural_value
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.ols_certify import supports_binary64_search
from app.services.effects.fit.predictions import (
    TOLERANCE,
    EffectsPredictor,
    FittedRegion,
    SettingPrediction,
    SettingSupport,
    limit_verdict,
)

__all__ = [
    "ResponseConstraint",
    "SettingOptimum",
    "finite_prediction",
    "search_optima",
    "supports_optimum_search",
]

OBJECTIVE_TIE_TOLERANCE = 1e-9
SETTING_TOLERANCE = 1e-6
type Setting = Mapping[str, str | float]


def finite_prediction(
    predictor: EffectsPredictor, setting: Setting, block: Level
) -> SettingPrediction | None:
    """Return the prediction, or nothing if any of its numbers exceeds the numeric range."""
    try:
        with np.errstate(over="raise", invalid="raise"):
            prediction = predictor.predict(setting, block=block)
    except (FloatingPointError, OverflowError):
        return None
    numbers = (
        prediction["estimate"],
        *prediction["confidence"],
        *prediction["prediction"],
        *prediction["one_sided"],
        prediction["support"]["leverage"],
        prediction["support"]["max_leverage"],
    )
    return prediction if all(map(math.isfinite, numbers)) else None


@dataclass(frozen=True)
class ResponseConstraint:
    """A one-unit limit and the model whose predictions must satisfy it."""

    predictor: EffectsPredictor
    limit: AnalysisPlanResponseLimit

    @cached_property
    def bounds(self) -> tuple[float, float]:
        """Return limits on the analysis scale, including unbounded sides."""
        lower, upper = self.limit.lower, self.limit.upper
        low = -math.inf if lower is None else lower
        high = math.inf if upper is None else upper
        if self.predictor.fit.log_scale:
            low = math.log(low) if low > 0 else -math.inf
            high = math.log(high) if high > 0 else -math.inf
        return low, high

    def interval_too_wide(self) -> bool:
        """Refuse only ranges narrower than a conservative one-unit width."""
        low, high = self.bounds
        if not math.isfinite(low) or not math.isfinite(high):
            return False
        fit = self.predictor.fit
        # The first QR coordinate of every prediction is 1/R₁₁. Use the
        # smaller of its represented magnitude and the exact intercept bound.
        intercept = min(abs(float(fit.r_inv[0, 0])), 1 / math.sqrt(len(fit.y)))
        error = math.nextafter(fit.sd * math.nextafter(intercept, 0.0), 0.0)
        width = math.nextafter(fit.critical * math.hypot(error, fit.sd), 0.0)
        if fit.log_scale:
            # Allow for the rounding of both exp endpoints in the reported verdict.
            assert self.limit.lower is not None and self.limit.upper is not None
            lower = math.nextafter(self.limit.lower, 0.0)
            if lower == 0:
                return False
            low = math.nextafter(math.log(lower), -math.inf)
            high = math.nextafter(math.log(math.nextafter(self.limit.upper, math.inf)), math.inf)
        return math.nextafter(high - low, math.inf) < 2 * width

    @cached_property
    def scale(self) -> float:
        """Measure variation in the fitted mean and prediction width in analysis units."""
        fit = self.predictor.fit
        scale = surface_scale(self.predictor.design, fit, tuple(self.predictor.region.points))
        return max(scale, fit.sd) or 1.0

    @cached_property
    def critical(self) -> float:
        if self.limit.lower is not None and self.limit.upper is not None:
            return self.predictor.fit.critical
        return self.predictor.one_sided_critical

    def slacks(self, setting: Setting, block: Level) -> list[float]:
        """Keep leverage and each active bound differentiable outside support."""
        evaluated = self.predictor.evaluate(setting, block=block)
        support = evaluated.support
        slacks = [support["max_leverage"] - support["leverage"]]
        width = evaluated.prediction_half_width(self.critical)
        origin = evaluated.fit.origin

        def slack(distance: float, bound: float) -> float:
            # Allow for rounding the fitted mean and the endpoint after a large shift.
            return (distance - width) / self.scale - max(1e-9, 2 * math.ulp(bound) / self.scale)

        low, high = self.bounds
        if math.isfinite(low):
            slacks.append(slack(origin - low + evaluated.centered, low))
        if math.isfinite(high):
            slacks.append(slack(high - origin - evaluated.centered, high))
        return slacks

    def verdict(self, setting: Setting, block: Level) -> EffectLimitVerdict:
        """Check final support and the strict verdict on the reported scale."""
        prediction = finite_prediction(self.predictor, setting, block)
        if prediction is None or prediction["support"]["status"] not in ("tested", "untested"):
            return "unknown"
        verdict = limit_verdict(prediction, lower=self.limit.lower, upper=self.limit.upper)
        return verdict["verdict"]

    def passes(self, setting: Setting, block: Level) -> bool:
        return self.verdict(setting, block) == "pass"


class SettingOptimum(TypedDict):
    """A supported optimum and its pointwise prediction for one categorical combination."""

    coded: dict[str, str | float]
    natural: dict[str, str | Decimal]
    prediction: SettingPrediction
    label: Literal["Run design point", "Predicted, not run"]
    on_leverage_boundary: bool
    on_box_face: bool


def _pick(
    points: np.ndarray, linear: np.ndarray, quadratic: np.ndarray, sign: int
) -> tuple[float, ...]:
    values = sign * (points * (linear + points @ quadratic)).sum(axis=1)
    best = values.min()
    tied = np.flatnonzero(values - best <= OBJECTIVE_TIE_TOLERANCE * max(1, abs(best)))
    for axis in range(points.shape[1]):
        coordinates = points[tied, axis]
        tied = tied[coordinates <= coordinates.min() + SETTING_TOLERANCE]
    # A solver iterate just inside a fitted endpoint can change a separate limit verdict.
    winners = points[tied[values[tied] == values[tied].min()]]
    return min(tuple(map(float, point)) for point in winners)


def _search(
    region: FittedRegion,
    fitted: set[tuple[float, ...]],
    row_at: Callable[[Iterable[float]], np.ndarray],
    linear: np.ndarray,
    quadratic: np.ndarray,
    sign: int,
    *,
    floor: float,
    bounds: Sequence[tuple[float, float]],
    coded_setting: Callable[[Iterable[float]], Setting],
    limits: Sequence[ResponseConstraint],
    block: Level,
) -> tuple[float, ...] | None:
    objective_scale = max(np.abs(linear).max(), np.abs(quadratic).max()) or 1.0
    scaled_linear = linear / objective_scale
    scaled_quadratic = quadratic / objective_scale

    def objective(point: np.ndarray) -> float:
        return float(sign * point @ (scaled_linear + scaled_quadratic @ point))

    def gradient(point: np.ndarray) -> np.ndarray:
        return sign * (scaled_linear + 2 * scaled_quadratic @ point)

    def slacks(point: np.ndarray) -> list[float]:
        values = [region.max_leverage - region.fit.prediction_leverage(row_at(point))]
        if limits:
            setting = coded_setting(point)
            for limit in limits:
                values.extend(limit.slacks(setting, block))
        return values

    def feasible(point: tuple[float, ...]) -> bool:
        if not region.contains(point, region.leverage(row_at(point))):
            return False
        setting = coded_setting(point)
        return all(limit.passes(setting, block) for limit in limits)

    center = tuple((low + high) / 2 for low, high in bounds)
    starts = {*fitted, center}
    curvature = sign * np.linalg.eigvalsh(quadratic)
    if not is_ridge(curvature, scale=objective_scale, floor=floor):
        point = tuple(map(float, stationary_point(linear, quadratic)))
        if (curvature > 0).all() and feasible(point):
            return point
        if region.contains(point, region.leverage(row_at(point))):
            starts.add(point)

    if limits:
        # A prediction bound can be flat at the center and turn back near a face.
        for axis, edges in enumerate(bounds):
            for edge in edges:
                start = list(center)
                start[axis] = (center[axis] + edge) / 2
                starts.add(tuple(start))

    candidates = starts.copy()
    for start in sorted(starts):
        result = minimize(
            objective,
            start,
            jac=gradient,
            bounds=bounds,
            constraints={"type": "ineq", "fun": slacks},
            method="SLSQP",
            options={"ftol": 1e-14},
        )
        # SLSQP can report a line-search failure at a feasible boundary optimum.
        candidates.add(tuple(map(float, result.x)))
    supported = [point for point in candidates if feasible(point)]
    return _pick(np.array(supported), scaled_linear, scaled_quadratic, sign) if supported else None


def supports_optimum_search(
    design: EffectsDesign, model: EffectsModel, objective: ResponseObjective | None
) -> bool:
    """Report whether the fitted model and objective admit a confirmation search."""
    return (
        model == "full_quadratic"
        and objective in (ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE)
        and bool(design.codes)
    )


def _on_leverage_boundary(support: SettingSupport) -> bool:
    return support["leverage"] >= support["max_leverage"] * (1 - TOLERANCE)


def search_optima(
    design: EffectsDesign,
    fit: EffectsOLS,
    fitted_settings: Sequence[tuple[Level, tuple[str, ...]]],
    *,
    model: EffectsModel,
    objective: ResponseObjective | None,
    limits: Sequence[ResponseConstraint] = (),
    block: Level = None,
) -> dict[tuple[str, ...], SettingOptimum | None]:
    """Search each fitted categorical combination for a supported response optimum.

    Supply only the (block, levels) pairs that contributed to the response fit. A combination
    without a feasible setting is absent. One whose optimum has a prediction that exceeds the
    numeric range maps to ``None``.
    """
    if not supports_optimum_search(design, model, objective):
        return {}
    sign = -1 if objective == ResponseObjective.MAXIMIZE else 1
    if any(limit.bounds[1] == -math.inf for limit in limits):
        return {}
    predictor = EffectsPredictor(design, fit, fitted_settings)
    if block is not None and not predictor.has_execution_block(block):
        raise ValueError(f"Unknown block {block!r}")
    if any(not predictor.shares_block(limit.predictor, block) for limit in limits):
        return {}
    region = predictor.region
    predictors = [predictor, *(limit.predictor for limit in limits)]
    if any(not supports_binary64_search(item.fit) for item in predictors):
        return {}
    bounds = []
    endpoints = {}
    for axis in region.numeric:
        name = design.factors[axis]
        coding = design.coding[name]
        assert isinstance(coding, EffectsNumericCoding)
        lows, highs = zip(*(item.physical_bounds(axis) for item in predictors), strict=True)
        low, high = max(lows), min(highs)
        if low > high:
            return {}
        left, right = coded_value(coding, low), coded_value(coding, high)
        bounds.append((left, right))
        # Inverting a rounded axial code can put the decimal outside the fitted range.
        endpoints[name] = {left: low, right: high}
    categories = tuple(
        key for key in region.points if all(key in item.region.points for item in predictors)
    )
    quadratic, slopes = quadratic_coefficients(
        design, surface_coefficients(design, fit), categories
    )
    optima: dict[tuple[str, ...], SettingOptimum | None] = {}
    for category, linear in zip(categories, slopes, strict=True):
        fixed = dict(zip(design.categorical, category, strict=True))
        if design.blocked and block is not None:
            fixed[0] = block

        def row_at(numeric: Iterable[float], fixed: dict[int, str] = fixed) -> np.ndarray:
            return design.row(fixed | dict(zip(design.codes, numeric, strict=True)))

        def coded_setting(
            numeric: Iterable[float], fixed: dict[int, str] = fixed
        ) -> dict[str, str | float]:
            point = fixed | dict(zip(design.codes, map(float, numeric), strict=True))
            return {name: point[i] for i, name in enumerate(design.factors, start=design.offset)}

        best = _search(
            region,
            region.points[category],
            row_at,
            linear,
            quadratic,
            sign,
            floor=fit.floor,
            bounds=bounds,
            coded_setting=coded_setting,
            limits=limits,
            block=block,
        )
        if best is None:
            continue
        coded = coded_setting(best)
        natural: dict[str, str | Decimal] = {}
        for name, value in coded.items():
            coding = design.coding[name]
            if isinstance(value, str):
                natural[name] = value
            elif value in endpoints[name]:
                natural[name] = endpoints[name][value]
            else:
                assert isinstance(coding, EffectsNumericCoding)
                natural[name] = natural_value(coding, value)
        prediction = finite_prediction(predictor, coded, block)
        if prediction is None:
            optima[category] = None
            continue
        support = prediction["support"]
        optima[category] = SettingOptimum(
            coded=coded,
            natural=natural,
            prediction=prediction,
            label="Run design point" if support["status"] == "tested" else "Predicted, not run",
            on_leverage_boundary=_on_leverage_boundary(support)
            or any(
                _on_leverage_boundary(limit.predictor.evaluate(coded, block=block).support)
                for limit in limits
            ),
            on_box_face=any(
                min(abs(value - low), abs(value - high)) <= TOLERANCE
                for value, (low, high) in zip(best, bounds, strict=True)
            ),
        )
    return optima
