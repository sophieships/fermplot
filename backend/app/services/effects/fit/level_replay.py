"""Repeat the decisions of a fit with residual variance on exact model rows."""

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import cached_property
from typing import NamedTuple

import numpy as np
from scipy import stats

from app.services.effects.fit.comparison_integration import bonferroni_upper
from app.services.effects.fit.comparison_simulation import contrast_spectrum
from app.services.effects.fit.critical_values import ComparisonCriticals
from app.services.effects.fit.design import EffectsDesign
from app.services.effects.fit.level_screen import ReportedComparisons, critical_shift
from app.services.effects.fit.term_precision import RECHECK, BoundaryTest

__all__ = ["ExactRows", "nested_residuals"]

# Exact angles between this many pairs of contrasts take about a second.
_MAX_ANGLES = 2**19


def nested_residuals(
    engine: BoundaryTest, design: EffectsDesign, index: int
) -> tuple[list[Fraction], list[Fraction]]:
    """Return the residual sums of squares with a term, and without it, for its Type II test.

    Removing columns from the full system gives both with one elimination. Each pivot is a
    principal minor, so the divisions are exact.
    """
    containing = [
        column
        for other, powers in enumerate(design.powers)
        if other != index and design.powers[index] <= powers
        for column in design.columns(other)
    ]
    columns = containing + design.columns(index)
    adj, divisor = engine.inverse
    table = np.hstack((adj[np.ix_(columns, columns)], engine.full[0][columns]))
    kinds = engine.values.shape[1]
    assert engine.residual is not None
    augmented = engine.residual
    residual = np.array([int(value * divisor) for value in augmented], dtype=object)
    for position in range(1, len(columns) + 1):
        pivot, row = table[0, 0], table[0]
        residual = (pivot * residual + row[-kinds:] ** 2) // divisor
        table = ((pivot * table[1:] - table[1:, :1] * row) // divisor)[:, 1:]
        divisor = pivot
        if position == len(containing):
            augmented = [Fraction(value, divisor) for value in residual]
    return augmented, [Fraction(value, divisor) for value in residual]


class _Directions(NamedTuple):
    """The contrasts with one control. ``kept`` marks the levels whose contrast has variance."""

    kept: np.ndarray
    correlation: np.ndarray
    angles: np.ndarray


class _LevelMoments(NamedTuple):
    """The marginal means of one variable and their covariance, as scaled integers.

    Contrasts come from these by subtraction, which keeps nearly equal levels apart.

    Attributes:
        means: One row per level, with a column for each kind of reading.
        covariance: The covariance matrix of the means in units of the residual variance.
    """

    means: np.ndarray
    covariance: np.ndarray

    def variances(self) -> np.ndarray:
        """Return the variance of the difference between each two levels."""
        own = self.covariance.diagonal()
        return own[:, None] + own - 2 * self.covariance

    def directions(self, control: int) -> _Directions:
        shared = self.covariance[control]
        covariance = self.covariance - shared - shared[:, None] + shared[control]
        kept = covariance.diagonal() > 0
        covariance = covariance[np.ix_(kept, kept)]
        scale = np.multiply.outer(covariance.diagonal(), covariance.diagonal())
        squares = covariance**2
        size = np.sqrt((squares / scale).astype(float))
        correlation = np.where(covariance < 0, -size, size)
        # Rounding 1 - r² after r would lose the angle between nearly parallel contrasts.
        sine = np.sqrt(((scale - squares) / scale).astype(float))
        return _Directions(kept, correlation, np.arctan2(sine, correlation))


def _turned(stored: _Directions, entered: _Directions) -> float:
    """Bound the change in the tail probability of the largest statistic at any cutoff.

    The derivative of that probability with respect to a correlation cos θ is at most
    1/(π sin θ) (Plackett 1954, Biometrika 41, 351-360), so an angle that changes by δ adds
    at most δ/π. Nothing bounds the change if a contrast exists on only one set of rows.
    """
    if not np.array_equal(stored.kept, entered.kept):
        return math.inf
    return float(np.abs(entered.angles - stored.angles).sum()) / math.tau


def _calculated(
    criticals: ComparisonCriticals, correlation: np.ndarray, *, one_sided: bool
) -> float | None:
    """Return a critical value within the work limit, unless it would need random draws."""
    family = criticals.admit(correlation, one_sided=one_sided)
    if family is None:
        return None
    if isinstance(family[0], str):
        rank = contrast_spectrum(np.round(correlation, 14))[0].shape[1]
        if rank > 2 and not rank == len(correlation) <= 5:
            return None
    return criticals.critical(family)


def _entered_criticals(
    comparisons: ReportedComparisons,
    stored: _LevelMoments,
    entered: _LevelMoments,
    criticals: ComparisonCriticals,
) -> Iterator[tuple[list[float], list[float]]]:
    """Yield lower and upper limits of the critical values on the entered levels.

    First bound the distance of each value from the reported one. Then calculate the values
    that this leaves wider than the error of a calculation.
    """
    df, level, one_sided = criticals.df, criticals.alpha, comparisons.with_best
    low, high = list(comparisons.criticals), list(comparisons.criticals)
    families, size = comparisons.families, len(stored.covariance)
    solvable = len(families) * size**2 <= _MAX_ANGLES
    wide = []
    for control, members in families.items():
        reported, mass, correlation = comparisons.criticals[members[0]], math.inf, None
        if solvable:
            directions = entered.directions(control)
            mass, correlation = _turned(stored.directions(control), directions), directions[1]
        if not mass:
            continue
        shift = critical_shift(mass, reported, size - 1, df, level, one_sided=one_sided)
        # The largest statistic has at least the tail of one contrast and at most their sum.
        least = min(reported, float(stats.t.isf(level if one_sided else level / 2, df)))
        most = max(reported, bonferroni_upper(size - 1, df, level, one_sided))
        ends = max(least, reported - shift), min(most, reported + shift)
        for index in members:
            low[index], high[index] = ends
        if correlation is not None and ends[1] - ends[0] > RECHECK * abs(reported):
            wide.append((members, correlation))
    yield [*low], [*high]
    for members, correlation in wide:
        value = _calculated(criticals, correlation, one_sided=one_sided)
        if value is not None:
            for index in members:
                low[index] = value - RECHECK * abs(value)
                high[index] = value + RECHECK * abs(value)
    if wide:
        yield low, high


@dataclass(frozen=True)
class ExactRows:
    """The decisions on one set of rows with residual variance.

    Attributes:
        stored: For entered rows, the stored rows that the reported critical values belong to.
    """

    design: EffectsDesign
    engine: BoundaryTest
    test_level: float
    stored: "ExactRows | None" = None
    _moments: dict[int, _LevelMoments] = field(default_factory=dict)

    @cached_property
    def _criticals(self) -> ComparisonCriticals:
        """Share the work limit of one response between its variables."""
        return ComparisonCriticals(self.engine.df, self.test_level)

    def _resolved(self, sums: list[Fraction], count: int) -> bool:
        residual = self.engine.residual
        assert residual is not None
        # The ratio can exceed binary64 where a tiny replicate difference is the only residual.
        if sums[0] > residual[0] * 2**1000:
            return True
        return self.engine._test(sums, count, self.test_level)[1] < self.test_level

    def detects(self, index: int) -> bool:
        """Repeat the Type II test of a term."""
        augmented, reduced = nested_residuals(self.engine, self.design, index)
        sums = [a - b for a, b in zip(reduced, augmented, strict=True)]
        return self._resolved(sums, len(self.design.columns(index)))

    def levels(self, _variable: int) -> tuple[Sequence[int], bool | None]:
        """Leave the order to the comparisons and the term decision to its test."""
        return (), None

    def moments(self, variable: int) -> _LevelMoments:
        """Solve all levels of a variable at once, so that contrasts need no more products."""
        if variable not in self._moments:
            levels = self.design.variables[variable]
            exact = [self.design.exact_row({variable: level}) for level in levels]
            rows = np.array(exact, dtype=object) * self.engine.widths
            scale = math.lcm(*(value.denominator for value in rows.flat))
            rows = np.array([[int(v * scale) for v in row] for row in rows], dtype=object)
            self._moments[variable] = _LevelMoments(
                rows @ self.engine.full[0], rows @ self.engine.inverse[0] @ rows.T
            )
        return self._moments[variable]

    def directions(
        self, comparisons: ReportedComparisons, _ranks: Sequence[int], best: int
    ) -> list[int | None]:
        """Return the direction of each comparison, or None if its critical value is too close."""
        moments = self.moments(comparisons.variable)
        if self.stored is None:
            return [*self._directions(comparisons, moments, best)]
        calls: list[int | None] = []
        for limits in _entered_criticals(
            comparisons,
            self.stored.moments(comparisons.variable),
            moments,
            self._criticals,
        ):
            low, high = (
                self._directions(replace(comparisons, criticals=values), moments, best)
                for values in limits
            )
            calls = [a if a == b else None for a, b in zip(low, high, strict=True)]
            if None not in calls:
                break
        return calls

    def _cutoff(self, critical: float) -> tuple[int, int]:
        """Return the ratio of a critical squared contrast to its variance, keeping the sign."""
        assert self.engine.residual is not None
        square = Fraction(critical) * abs(Fraction(critical))
        cutoff = square * self.engine.residual[0] * self.engine.inverse[1] / self.engine.df
        return cutoff.numerator, cutoff.denominator

    def _directions(
        self, comparisons: ReportedComparisons, moments: _LevelMoments, best: int
    ) -> list[int]:
        cutoffs = {critical: self._cutoff(critical) for critical in set(comparisons.criticals)}
        cuts = [cutoffs[critical] for critical in comparisons.criticals]
        variances = moments.variances()
        if comparisons.with_best:
            lead = best * (moments.means[:, :1] - moments.means[:, 0])
            calls = _best_calls(lead * abs(lead), variances, cuts)
            return [calls[level] for level, _ in comparisons.pairs]
        found = []
        for (level, reference), adjustment, (cut, scale) in zip(
            comparisons.pairs, comparisons.adjustments, cuts, strict=True
        ):
            changes = (moments.means[level] - moments.means[reference]).tolist()
            variance = variances[level, reference]
            if variance and adjustment == "pointwise":
                unit = self.engine.inverse[1] * variance
                detected = self._resolved([Fraction(v * v, unit) for v in changes], 1)
            else:
                detected = changes[0] ** 2 * scale > cut * variance
            found.append(((changes[0] > 0) - (changes[0] < 0)) * detected)
        return found


def _best_calls(lead: np.ndarray, variances: np.ndarray, cuts: list[tuple[int, int]]) -> list[int]:
    """Repeat Hsu's constrained comparisons on signed squares, without a square root.

    Two levels with the same coded row tie exactly. Their comparison rules out neither level,
    and neither is then the only best level.
    """
    cut, scale = np.array(cuts, dtype=object).T
    tied = variances == 0
    possible = ((lead * scale[:, None] > -cut[:, None] * variances) | tied).all(axis=1)
    rivals = ((lead * scale < cut * variances) | tied) & possible
    np.fill_diagonal(rivals, False)
    return (possible.astype(int) - rivals.any(axis=1)).tolist()
