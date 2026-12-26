"""Outward bounds for one-unit Effects predictions over a coded equipment box."""

import math
import sys
from dataclasses import dataclass

import numpy as np

from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.optimum import ResponseConstraint
from app.services.effects.fit.predictions import Bounds, EffectsPredictor


def _down(value: float) -> float:
    return math.nextafter(value, -math.inf)


def _up(value: float) -> float:
    return math.nextafter(value, math.inf)


def _product(x: Bounds, y: Bounds, *, square: bool) -> Bounds:
    if square:
        squares = x[0] * x[0], x[1] * x[1]
        low = 0.0 if x[0] <= 0 <= x[1] else min(squares)
        # The model row uses pow for squares, which can differ from multiplication.
        return _down(_down(low)), _up(_up(max(squares)))
    products = [a * b for a in x for b in y]
    return _down(min(products)), _up(max(products))


def _row(predictor: EffectsPredictor, block: str | None, box: tuple[Bounds, ...]) -> np.ndarray:
    design = predictor.design
    row: list[Bounds] = [(1.0, 1.0)]
    if design.blocked:
        for level in design.variables[0][1:]:
            indicator = float(level == block)
            row.append((indicator, indicator))
    axes = dict(zip(design.codes, box, strict=True))
    for term in design.terms[design.offset :]:
        x = axes[term[0]]
        row.append(x if len(term) == 1 else _product(x, axes[term[1]], square=term[0] == term[1]))
    return np.array(row)


def _projections(row: np.ndarray, weights: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Bound both the interval reduction and any BLAS ordering of each dot product."""
    low, high = (weights * column for column in row.T)
    magnitude = np.maximum(abs(low), abs(high)).sum(axis=1)
    radius = 4 * (len(row) + 4) * sys.float_info.epsilon * (magnitude + sys.float_info.min)
    if not np.isfinite(magnitude + radius).all():
        raise FloatingPointError("Unbounded projection")
    return (
        np.nextafter(np.minimum(low, high).sum(axis=1) - radius, -np.inf),
        np.nextafter(np.maximum(low, high).sum(axis=1) + radius, np.inf),
    )


def _mean_bounds(row: np.ndarray, predictor: EffectsPredictor) -> Bounds:
    """Enclose the centered mean, including both outcomes of an uncertain zero test."""
    fit = predictor.fit
    weights = fit.centered_weights
    lower, upper = _projections(row, weights[:2])
    lo = _down(float(lower[0]) + float(lower[1]))
    hi = _up(float(upper[0]) + float(upper[1]))

    absolute = np.sort(abs(row), axis=1)
    absolute[(row[:, 0] <= 0) & (row[:, 1] >= 0), 0] = 0
    smallest, largest = _projections(absolute, weights[2:])
    if lo <= largest[0] and hi >= -largest[0]:
        lo, hi = min(lo, 0.0), max(hi, 0.0)
    # Refinement can move a small coefficient beyond the rounding of its two stored parts.
    if predictor.precision.needs_refinement(absolute[:, 1], lo, hi):
        refined_low, refined_high = _projections(row, predictor.precision.refined_weights[None, :])
        lo, hi = min(lo, float(refined_low[0])), max(hi, float(refined_high[0]))
    if lo > largest[0] or hi < -largest[0]:
        return lo, hi
    threshold = min(fit.mean_zero_limit, max(0.0, float(smallest[0])))
    return (lo if lo < -threshold else 0.0, hi if hi > threshold else 0.0)


def _endpoints(fit: EffectsOLS, centered: Bounds, width: float) -> Bounds:
    """Restore the origin after widening, as in the reported prediction."""
    left = _down(fit.origin + _down(centered[0] - width))
    right = _up(fit.origin + _up(centered[1] + width))
    if fit.log_scale:
        left, right = _down(_down(fit.back(left))), _up(_up(fit.back(right)))
    if not math.isfinite(left) or not math.isfinite(right):
        raise FloatingPointError("Unbounded prediction interval")
    return left, right


@dataclass(frozen=True, slots=True)
class PredictionSurface:
    """One fitted response, optionally subject to strict one-unit limits."""

    predictor: EffectsPredictor
    constraint: ResponseConstraint | None

    def passes(self, block: str | None, box: tuple[Bounds, ...]) -> bool:
        """Return true only if every row is supported and its reported bounds pass."""
        predictor, fit = self.predictor, self.predictor.fit
        region = predictor.region
        if any(lo < a or hi > b for (lo, hi), (a, b) in zip(box, region.bounds, strict=True)):
            return False
        row = _row(predictor, block, box)
        low, high = _projections(row, fit.r_inv.T)
        norm2 = float(np.square(np.maximum(abs(low), abs(high))).sum())
        rounding = 4 * (len(row) + 2) * sys.float_info.epsilon
        leverage = _up(norm2 + rounding * (norm2 + sys.float_info.min))
        if not leverage <= region.leverage_limit:
            return False
        centered = _mean_bounds(row, predictor)
        error = _up(_up(math.sqrt(leverage)) * fit.sd)
        radius = _up(_up(math.hypot(error, fit.sd)))
        # Even with just one active endpoint, predict() must return both intervals.
        left, right = (
            _endpoints(fit, centered, _up(fit.critical * radius))
            if predictor.exact is None
            else predictor.exact.enclosure(row)
        )
        if self.constraint is None:
            return True
        limit = self.constraint.limit
        a, b = limit.lower, limit.upper
        if predictor.exact is None and self.constraint.critical != fit.critical:
            left, right = _endpoints(fit, centered, _up(self.constraint.critical * radius))
        if predictor.exact is None and fit.errorless is not None:
            left, right = fit.errorless.enclose_tested(row, (left, right))
        return (a is None or left > a) and (b is None or right < b)
