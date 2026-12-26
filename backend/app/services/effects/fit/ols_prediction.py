"""Evaluate OLS prediction rows and endpoints when large coefficients cancel."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property

import numpy as np

from app.services.effects.fit.design import EffectsDesign, Level, binary_weights
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.term_precision import RECHECK


def mean_coefficients(fit: EffectsOLS) -> list[Fraction]:
    """Return the weights that the reported mean puts on a model row, without rounding them."""
    if fit.exact is not None:
        return fit.exact.coefficients
    base, correction = fit.centered_weights[:2].tolist()
    weights = [Fraction(a) + Fraction(b) for a, b in zip(base, correction, strict=True)]
    return [weights[0] + Fraction(fit.origin), *weights[1:]]


def rounded_prediction(fit: EffectsOLS, value: Fraction) -> float:
    """Round a refined mean or endpoint on the response scale."""
    return fit.represented.rounded(value) if fit.represented is not None else fit.back(float(value))


def reported_prediction(
    fit: EffectsOLS, centered: float, refined: Fraction | None, shift: float = 0.0
) -> float:
    """Widen before restoring the origin, or shift the unrounded absolute mean directly."""
    if refined is None:
        return fit.back(fit.origin + (centered + shift))
    return rounded_prediction(fit, refined + Fraction(shift))


@dataclass(frozen=True)
class PredictionPrecision:
    """Share the cancellation check across predictions and equipment enclosures."""

    design: EffectsDesign
    fit: EffectsOLS

    @cached_property
    def refined_weights(self) -> np.ndarray:
        """Round each refined coefficient once for outward projection bounds."""
        weights = np.array(self.fit.refined_coefficients, dtype=float)
        weights.setflags(write=False)
        return weights

    @cached_property
    def _block_low(self) -> np.ndarray:
        # Blocks are additive. Only their averaged indicators have a remainder,
        # so every complete setting gives the same low weights.
        fixed = {i: levels[0] for i, levels in enumerate(self.design.levels, self.design.offset)}
        return binary_weights(self.design.exact_row(fixed))[1]

    @cached_property
    def _guard_weights(self) -> np.ndarray:
        """Bound the comparison guard without projecting each trial row onto all units."""
        fit = self.fit
        # Q preserves length, so Cauchy-Schwarz bounds the recording error by
        # the spacing norm times the length of the row projected through R⁻¹.
        maximum = 1.0 if fit.log_scale else float(abs(fit.y + fit.origin).max())
        spacing = math.sqrt(len(fit.y)) * math.ulp(maximum)
        scale = RECHECK * float(abs(fit.y).max()) + 4 * spacing
        return scale * np.hypot.reduce(fit.r_inv, axis=1)

    def needs_refinement(self, magnitude: np.ndarray, low: float, high: float) -> bool:
        """Whether a centered prediction or enclosure can meet the guard around zero."""
        guard = float(magnitude @ self._guard_weights)
        origin = self.fit.origin
        return low + origin <= guard and high + origin >= -guard and self.fit.exact is None

    def center(
        self, fixed: Mapping[int, Level | float], row: np.ndarray
    ) -> tuple[float, Fraction | None]:
        """Return the centered estimate and, after cancellation, the unrounded absolute mean."""
        design, fit = self.design, self.fit
        average = design.blocked and 0 not in fixed
        value = fit.centered_estimate(row, self._block_low if average else None)
        if not self.needs_refinement(abs(row), value, value):
            return value, None
        if average and fit.represented is not None:
            pair = fit.represented.marginal(design, fixed)
            if pair is not None:
                return float(pair[0] - Fraction(fit.origin)), pair[0]
        center = fit.refined_estimate(design.exact_row(fixed))
        return float(center - Fraction(fit.origin)), center
