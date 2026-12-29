"""Outward bounds for one-unit Effects predictions over a coded equipment box."""

import math
import sys
from dataclasses import dataclass

import numpy as np

from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.optimum import ResponseConstraint
from app.services.effects.fit.predictions import Bounds, EffectsPredictor


def _product(x: Bounds, y: Bounds, *, square: bool) -> Bounds:
    if square:
        squares = x[0] * x[0], x[1] * x[1]
        low = 0.0 if x[0] <= 0 <= x[1] else min(squares)
        return math.nextafter(low, -math.inf), math.nextafter(max(squares), math.inf)
    products = [a * b for a in x for b in y]
    return math.nextafter(min(products), -math.inf), math.nextafter(max(products), math.inf)


def _row(predictor: EffectsPredictor, block: str | None, box: tuple[Bounds, ...]) -> np.ndarray:
    design = predictor.design
    row: list[Bounds] = [(1.0, 1.0)]
    if design.blocked:
        row.extend(
            (float(level == block), float(level == block)) for level in design.variables[0][1:]
        )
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


def _endpoints(fit: EffectsOLS, centered: Bounds, width: float) -> Bounds:
    """Restore the origin after widening, as in the reported prediction."""
    left = math.nextafter(fit.origin + math.nextafter(centered[0] - width, -math.inf), -math.inf)
    right = math.nextafter(fit.origin + math.nextafter(centered[1] + width, math.inf), math.inf)
    if fit.log_scale:
        left = math.nextafter(math.nextafter(fit.back(left), -math.inf), -math.inf)
        right = math.nextafter(math.nextafter(fit.back(right), math.inf), math.inf)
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
        leverage = math.nextafter(norm2 + rounding * (norm2 + sys.float_info.min), math.inf)
        if not leverage <= region.leverage_limit * (1 - 1e-10):
            return False
        lo_m, hi_m = _projections(row, fit.centered_beta[None, :])
        centered = (float(lo_m[0]), float(hi_m[0]))
        if fit.zero_variance:
            if self.constraint is not None:
                return False
            _endpoints(fit, centered, 0.0)
            return True
        error = math.nextafter(math.nextafter(math.sqrt(leverage), math.inf) * fit.sd, math.inf)
        radius = math.nextafter(math.nextafter(math.hypot(error, fit.sd), math.inf), math.inf)
        left, right = _endpoints(fit, centered, math.nextafter(fit.critical * radius, math.inf))
        if self.constraint is None:
            return True
        limit = self.constraint.limit
        a, b = limit.lower, limit.upper
        if self.constraint.critical != fit.critical:
            left, right = _endpoints(
                fit, centered, math.nextafter(self.constraint.critical * radius, math.inf)
            )
        return (a is None or left > a) and (b is None or right < b)
