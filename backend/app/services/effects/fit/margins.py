"""Rank and compare the marginal means of one block or factor."""

import math
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import cache
from itertools import combinations, pairwise
from typing import NamedTuple

import numpy as np

from app.services.effects.fit.design import EffectsDesign, binary_weights
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.recorded import RepresentedFit
from app.services.effects.fit.term_precision import RECHECK

__all__ = ["Margin", "exact_level_sum", "ranked_levels", "variable_margin"]


class _ExactMeans(NamedTuple):
    """One variable's marginal means before rounding.

    ``means`` gives the sign of every contrast. ``ranks`` has the same order, with one
    number for all levels that tie.
    """

    means: list[Fraction]
    ranks: list[int]


@dataclass(frozen=True, slots=True)
class Margin:
    """The rows of one variable's levels and the error stratum of their contrasts.

    ``low`` holds what rounding removed from the rows. ``exact`` holds the marginal means
    before rounding if that stratum has no residual variance or two of them nearly cancel.
    """

    fit: EffectsOLS
    rows: np.ndarray
    low: np.ndarray
    exact: _ExactMeans | None = None

    def contrast(self, level: int, reference: int) -> tuple[float, float]:
        """Return a difference between two levels and its standard error."""
        change = self._change(level, reference)
        estimate = self.represented(level, reference) if change is None else float(change)
        return estimate, self.standard_error(level, reference)

    def _change(self, level: int, reference: int) -> Fraction | None:
        if self.exact is None:
            return None
        if self.exact.ranks[level] == self.exact.ranks[reference]:
            return Fraction()
        return self.exact.means[level] - self.exact.means[reference]

    def reported(self, value: float, level: int, reference: int) -> float:
        """Return a value on the response scale, and round once if it is the exact change."""
        change, exact = self._change(level, reference), self.fit.represented
        if change is None or exact is None or value != float(change):
            return self.fit.back(value)
        return exact.rounded(change)

    def standard_error(self, level: int, reference: int) -> float:
        """Return the standard error of a difference between two levels."""
        return self.fit.standard_error(self.rows[level] - self.rows[reference])

    def represented(self, level: int, reference: int) -> float:
        """Return a difference between two levels on the represented readings, without ties."""
        if self.exact is not None:
            means = self.exact.means
            return float(means[level] - means[reference])
        a, b = self.rows[level], self.rows[reference]
        row = a - b
        terms = zip(a.tolist(), b.tolist(), row.tolist(), strict=True)
        low = np.array([math.fsum((x, -y, -d)) for x, y, d in terms])
        low += self.low[level] - self.low[reference]
        return self.fit.centered_estimate(row, low)

    def hides(self, change: Fraction, level: int, reference: int) -> bool:
        """Whether a change from rounding is too small beside the error to affect a decision.

        A contrast without error has its own rules for rounding.
        """
        error = self.standard_error(level, reference)
        return not error or abs(change) <= RECHECK * error

    def rounds_to_zero(self, change: Fraction, level: int, reference: int) -> bool:
        """Whether only the rounding of the fit separates two levels."""
        row = self.rows[level] - self.rows[reference]
        return self.fit.rounds_to_zero(row, float(change))

    def near(self, fit: EffectsOLS, level: int, reference: int, gap: float) -> bool:
        """Whether a difference is too small beside the readings of the whole fit to trust."""
        return not abs(gap) > fit.comparison_guard(self.rows[level] - self.rows[reference])


def _ranks(
    design: EffectsDesign,
    fit: EffectsOLS,
    margin: Margin,
    variable: int,
    exact: RepresentedFit,
    means: list[Fraction],
    *,
    refined: bool,
) -> list[int]:
    """Number the levels in the order of their represented means, with one number for each tie."""
    levels = design.variables[variable]
    tested = not margin.fit.sd

    @cache
    def planned(level: int) -> tuple[Fraction, Fraction | None]:
        """Return the means that can prove a tie. Rounded codes must not separate them."""
        pair = exact.unrounded_marginal(design, {variable: levels[level]}, tested=tested)
        return pair[0], pair[1] if exact.can_tie(*pair) else None

    def tied(i: int, j: int) -> bool:
        if exact.equal(means[i], means[j]):
            return True
        change = means[j] - means[i]
        if refined:
            if tested and not margin.fit.boundary.rounded:
                row = margin.rows[j] - margin.rows[i]
                sensitivity = abs(row) @ np.hypot.reduce(margin.fit.r_inv, axis=1)
                if abs(change) > 2 * margin.fit.refined_residual_norm * sensitivity:
                    return False
            return margin.rounds_to_zero(change, j, i)
        if not margin.near(fit, j, i, float(change)):
            return False
        if not margin.hides(change, j, i):
            return False
        return any(
            a is not None and b is not None and exact.equal(a, b)
            for a, b in zip(planned(i), planned(j), strict=True)
        ) or (tested and margin.fit.boundary.rounded and margin.rounds_to_zero(change, j, i))

    order = sorted(range(len(levels)), key=means.__getitem__)
    groups = [order[:1]]
    for a, b in pairwise(order):
        if tied(a, b):
            groups[-1].append(b)
        else:
            groups.append([b])

    ranks, rank = [0] * len(order), 0
    for group in groups:
        # Ties of different kinds can link two levels that differ in both fits. Then keep the
        # differences, unless the whole fit is known only up to rounding.
        joined = all(tied(i, j) for i, j in combinations(group, 2)) or (
            tested and margin.fit.boundary.rounded
        )
        for position, level in enumerate(group):
            if position and not joined:
                rank += not exact.equal(means[group[position - 1]], means[level])
            ranks[level] = rank
        rank += 1
    return ranks


def _exact_means(
    design: EffectsDesign, fit: EffectsOLS, margin: Margin, variable: int
) -> _ExactMeans | None:
    """Return the marginal means before rounding, refined if the model is too large to solve."""
    exact = fit.represented
    if exact is None:
        return None
    means = exact.level_means(design, variable, tested=not margin.fit.sd)
    refined = means is None
    if means is None:
        rows = [design.exact_row({variable: level}) for level in design.variables[variable]]
        means = [margin.fit.refined_estimate(row, check_zero=False) for row in rows]
    ranks = _ranks(design, fit, margin, variable, exact, means, refined=refined)
    return _ExactMeans(means, ranks)


def variable_margin(
    design: EffectsDesign,
    fit: EffectsOLS,
    error_fit: EffectsOLS,
    variable: int,
    *,
    exact: bool = False,
) -> Margin:
    """Average a variable's levels over the others, with the error stratum of its contrasts.

    Pass ``exact`` to evaluate the means exactly even if no two of them nearly cancel.
    """
    weights = [
        binary_weights(design.exact_row({variable: level})) for level in design.variables[variable]
    ]
    rows, low = (np.array(part) for part in zip(*weights, strict=True))
    margin = Margin(error_fit, rows, low)
    if error_fit.sd and not exact and not any(error_fit.loses_digits(row) for row in rows):
        # The guard obeys the triangle inequality. If it separates neighbors, it separates all.
        gaps = [margin.contrast(level, 0)[0] for level in range(len(rows))]
        order = sorted(range(len(rows)), key=gaps.__getitem__)
        if not any(margin.near(fit, b, a, margin.contrast(b, a)[0]) for a, b in pairwise(order)):
            return margin
    return replace(margin, exact=_exact_means(design, fit, margin, variable))


def exact_level_sum(
    design: EffectsDesign, fit: EffectsOLS, error_fit: EffectsOLS, variable: int
) -> Fraction | None:
    """Return the sum of squares between a variable's marginal means in a balanced crossing.

    It equals the variable's Type II sum of squares there, and is zero if all levels tie.
    Return nothing for any other design, or if the exact means are not available.
    """
    exact = fit.represented
    if exact is None or not exact.keeps_totals(design, (variable,)):
        return None
    margin = variable_margin(design, fit, error_fit, variable, exact=True)
    if margin.exact is None:
        return None
    if not any(margin.exact.ranks):
        return Fraction()
    means = margin.exact.means
    center = sum(means, Fraction()) / len(means)
    squares = sum(((mean - center) ** 2 for mean in means), Fraction())
    return squares * len(fit.x) / len(means)


def ranked_levels(margin: Margin, *, maximize: bool) -> tuple[int, ...]:
    """Rank by one unrounded score per level so that the ordering is transitive."""
    if margin.exact is not None:
        return tuple(
            sorted(range(len(margin.rows)), key=margin.exact.ranks.__getitem__, reverse=maximize)
        )
    base, correction, _ = margin.fit.centered_weights
    beta = [
        Fraction(a) + Fraction(b) for a, b in zip(base.tolist(), correction.tolist(), strict=True)
    ]

    def score(level: int) -> Fraction:
        # A common reference can hide a small step, and pairwise numerical zeros can form chains.
        terms = zip(margin.rows[level].tolist(), margin.low[level].tolist(), beta, strict=True)
        return sum(((Fraction(a) + Fraction(b)) * weight for a, b, weight in terms), Fraction())

    return tuple(sorted(range(len(margin.rows)), key=score, reverse=maximize))
