"""Rank and compare the marginal means of one block or factor."""

import math
from dataclasses import dataclass
from fractions import Fraction

import numpy as np

from app.services.effects.fit.design import EffectsDesign, binary_weights
from app.services.effects.fit.ols import EffectsOLS


@dataclass(frozen=True, slots=True)
class Margin:
    """Rows for all levels of a variable, exactly and in two binary64 parts."""

    fit: EffectsOLS
    exact: list[list[Fraction]]
    rows: np.ndarray
    low: np.ndarray

    def contrast(self, level: int, reference: int) -> tuple[float, float]:
        """Evaluate the difference before rounding the two marginal means."""
        a, b = self.rows[level], self.rows[reference]
        row = a - b
        if self.fit.sd and self.fit.loses_digits(row):
            pairs = zip(self.exact[level], self.exact[reference], strict=True)
            change = self.fit.refined_estimate([x - y for x, y in pairs])
            return float(change), self.fit.standard_error(row)
        terms = zip(a.tolist(), b.tolist(), row.tolist(), strict=True)
        low = np.array([math.fsum((x, -y, -d)) for x, y, d in terms])
        low += self.low[level] - self.low[reference]
        return self.fit.centered_estimate(row, low), self.fit.standard_error(row)


def variable_margin(design: EffectsDesign, error_fit: EffectsOLS, variable: int) -> Margin:
    """Average model rows over the other variables' declared levels."""
    exact = [design.exact_row({variable: level}) for level in design.variables[variable]]
    rows, low = (np.array(part) for part in zip(*map(binary_weights, exact), strict=True))
    return Margin(error_fit, exact, rows, low)


def ranked_levels(margin: Margin, *, maximize: bool) -> tuple[int, ...]:
    """Rank by one unrounded score per level so that the ordering is transitive."""
    if margin.fit.sd and any(margin.fit.loses_digits(row) for row in margin.rows):
        beta = margin.fit.refined_coefficients
    else:
        base, correction, _ = margin.fit.centered_weights
        beta = [
            Fraction(a) + Fraction(b)
            for a, b in zip(base.tolist(), correction.tolist(), strict=True)
        ]

    def score(level: int) -> Fraction:
        # A common reference can hide a small step, and pairwise numerical zeros can form chains.
        terms = zip(margin.exact[level], beta, strict=True)
        return sum((a * weight for a, weight in terms if a), Fraction())

    return tuple(sorted(range(len(margin.rows)), key=score, reverse=maximize))
