"""Rank and compare the marginal means of one block or factor."""

import math
from dataclasses import dataclass

import numpy as np

from app.services.effects.fit.design import EffectsDesign, binary_weights
from app.services.effects.fit.ols import EffectsOLS


@dataclass(frozen=True, slots=True)
class Margin:
    """Rows for all levels of a variable and the parts lost to rounding each row."""

    fit: EffectsOLS
    rows: np.ndarray
    low: np.ndarray

    def contrast(self, level: int, reference: int) -> tuple[float, float]:
        """Evaluate the difference before rounding the two marginal means."""
        a, b = self.rows[level], self.rows[reference]
        row = a - b
        terms = zip(a.tolist(), b.tolist(), row.tolist(), strict=True)
        low = np.array([math.fsum((x, -y, -d)) for x, y, d in terms])
        low += self.low[level] - self.low[reference]
        return self.fit.centered_estimate(row, low), self.fit.standard_error(row)


def variable_margin(design: EffectsDesign, error_fit: EffectsOLS, variable: int) -> Margin:
    """Average model rows over the other variables' declared levels."""
    weights = [
        binary_weights(design.exact_row({variable: level})) for level in design.variables[variable]
    ]
    rows, low = (np.array(part) for part in zip(*weights, strict=True))
    return Margin(error_fit, rows, low)


def ranked_levels(margin: Margin, *, maximize: bool) -> tuple[int, ...]:
    """Order level differences from one reference, breaking ties in design order."""
    levels = range(len(margin.rows))
    means = [margin.contrast(level, 0)[0] for level in levels]
    return tuple(sorted(levels, key=means.__getitem__, reverse=maximize))
