"""Rank and compare the marginal means of one block or factor."""

import math
from dataclasses import dataclass
from fractions import Fraction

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
    """Rank by one unrounded score per level so that the ordering is transitive."""
    base, correction, _ = margin.fit.centered_weights
    beta = [
        Fraction(a) + Fraction(b) for a, b in zip(base.tolist(), correction.tolist(), strict=True)
    ]

    def score(level: int) -> Fraction:
        # A common reference can hide a small step, and pairwise numerical zeros can form chains.
        terms = zip(margin.rows[level].tolist(), margin.low[level].tolist(), beta, strict=True)
        return sum(((Fraction(a) + Fraction(b)) * weight for a, b, weight in terms), Fraction())

    return tuple(sorted(range(len(margin.rows)), key=score, reverse=maximize))
