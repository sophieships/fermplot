"""High-precision checks of small, borderline F tests and pointwise contrasts."""

import math
from collections.abc import Sequence
from decimal import Decimal, localcontext
from fractions import Fraction
from functools import cached_property
from itertools import product
from typing import NamedTuple

import numpy as np
from scipy import stats

from app.services.effects.fit.distribution_tails import f_tail, student_mass, student_quantile
from app.services.effects.fit.measurements import (
    StratumMeans,
    UnitMeans,
    centered_parts,
    reported_exp,
)
from app.services.exact_design import (
    GRAM_BITS,
    adjugate,
    gram_bits,
    integer_columns,
    solve_gram,
)

# This only selects calculations to repeat. The decision still uses a strict comparison.
RECHECK = 2.0**-20
# The squares of two tiny codes can leave an endpoint only 1e-1300 from a midpoint.
_MAX_DIGITS = 1600
# Forming a Gram matrix costs this many entries times the column count.
_MAX_ENTRIES = 2**15


def _decimal(value: Fraction) -> Decimal:
    return Decimal(value.numerator) / value.denominator


type Endpoint = Fraction | Decimal


def _exact_width(squared_error: Fraction, level: float) -> Fraction | None:
    """For two error degrees of freedom, the central probability is t / √(2 + t²)."""
    mass = 1 - Fraction(str(level))
    square = squared_error * 2 * mass**2 / (1 - mass**2)
    width = Fraction(math.isqrt(square.numerator), math.isqrt(square.denominator))
    return width if width * width == square else None


def _near_midpoint(value: Decimal, uncertainty: Decimal) -> bool:
    """Can the last working digits decide which binary64 neighbor is closer?"""
    rounded = float(value)
    if not math.isfinite(rounded):
        return False
    difference = value - Decimal.from_float(rounded)
    neighbor = math.nextafter(rounded, -math.inf if difference < 0 else math.inf)
    spacing = Decimal.from_float(abs(neighbor - rounded))
    return abs(2 * abs(difference) - spacing) <= uncertainty


class Span(NamedTuple):
    """The ends of an interval that holds a number. They coincide after an exact solve."""

    low: Fraction
    high: Fraction


def _interval(
    estimate: Fraction, squared_error: Fraction, df: int, level: float, *, contact: bool = False
) -> tuple[Decimal, Endpoint, Endpoint, Endpoint, bool]:
    """Return the error, half-width and ends, and whether each end rounds only one way."""
    exact = abs(estimate) if contact else _exact_width(squared_error, level) if df == 2 else None
    digits = 50
    while True:
        with localcontext(prec=digits):
            error = _decimal(squared_error).sqrt()
            if exact is not None:
                return error, exact, estimate - exact, estimate + exact, True
            value, width = _decimal(estimate), student_quantile(df, level, digits) * error
            low, high = value - width, value + width
            uncertainty = (abs(value) + width).scaleb(4 - digits)
            settled = (
                min(abs(low), abs(high)) >= width.scaleb(25 - digits)
                and not _near_midpoint(low, uncertainty)
                and not _near_midpoint(high, uncertainty)
            )
            if settled or digits == _MAX_DIGITS:
                return error, width, low, high, settled
            digits *= 2


def _ratio(value: Endpoint) -> float:
    return reported_exp(_decimal(value) if isinstance(value, Fraction) else value)


class BoundaryTest:
    """Check borderline decisions on the fixed design with unrounded unit means.

    A second right-hand side can supply evidence of exact contact on the
    recorded decimals. It never supplies fitted coefficients or variance.

    Units at one setting enter through their total, so replication does not add work. A
    model with as many settings as columns fits the setting means and needs no elimination.

    For a split-plot stratum pass its projected means and its degrees of freedom. The
    terms and marginal contrasts tested there have no part in the other stratum.
    """

    def __init__(
        self, x: np.ndarray, y: np.ndarray, means: UnitMeans | StratumMeans | None, df: int
    ) -> None:
        self.df = df
        settings: dict[tuple[float, ...], int] = {}
        self.setting = [settings.setdefault(row, len(settings)) for row in map(tuple, x.tolist())]
        self.rows, self.widths = integer_columns(np.array(list(settings)))
        self.counts = np.array(np.bincount(self.setting).tolist(), dtype=object)
        inputs = [means.represented if means is not None else [Fraction(v) for v in y.tolist()]]
        if means is not None and means.conversion is not None:
            inputs.append(means.recorded)
        self.scale = math.lcm(*(v.denominator for values in inputs for v in values))
        self.values = np.array(
            [[int(v * self.scale) for v in values] for values in inputs], dtype=object
        ).T
        self.totals = np.zeros((len(settings), len(inputs)), dtype=object)
        np.add.at(self.totals, self.setting, self.values)
        self._every = list(range(x.shape[1]))

    def _affordable(self, columns: list[int]) -> bool:
        """Limit one elimination. Indicators admit more columns than long numeric codes."""
        rows, count = self.rows[:, columns], len(columns)
        return rows.size <= _MAX_ENTRIES and (
            (count <= 32 and count * max(abs(rows).flat).bit_length() <= 4096)
            or gram_bits(rows, len(self.values)) <= GRAM_BITS
        )

    @cached_property
    def solvable(self) -> bool:
        """Whether the coefficients of the whole model are within the work limit."""
        return self._affordable(self._every)

    @property
    def support_solvable(self) -> bool:
        """Budget one inverse, counting short indicator columns at their actual widths."""
        if self.solvable:
            return True
        if self.rows.size > _MAX_ENTRIES or self.rows.shape[1] > 64:
            return False
        return sum(v.bit_length() for v in abs(self.rows).max(axis=0)) <= 4096

    @cached_property
    def inverse(self) -> tuple[np.ndarray, int]:
        """Share one elimination between the residual and every target contrast."""
        result = adjugate((self.rows.T * self.counts) @ self.rows)
        assert result is not None
        return result

    @cached_property
    def full(self) -> tuple[np.ndarray, int]:
        adj, determinant = self.inverse
        return adj @ (self.rows.T @ self.totals), determinant

    def coefficients(self) -> list[Fraction]:
        """Retain category offsets and shared slopes until their sum is formed."""
        beta, determinant = self.full
        scale = determinant * self.scale
        return [Fraction(v, scale) for v in (beta[:, 0] * self.widths).tolist()]

    def solution(self, origin: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return the coefficients in two binary64 parts, and the residuals.

        The intercept is relative to an origin already subtracted from the response.
        """
        beta, determinant = self.full
        fitted = (self.rows @ beta[:, 0])[self.setting]
        left = self.values[:, 0] * determinant - fitted
        scale = determinant * self.scale
        coefficients = self.coefficients()
        coefficients[0] -= Fraction(origin)
        return (
            *centered_parts(coefficients, Fraction()),
            np.array([float(Fraction(v, scale)) for v in left.tolist()]),
        )

    def defect(self, coefficients: Sequence[Fraction]) -> np.ndarray:
        """Round y − Xb once, even when individual rows cancel beyond two float parts."""
        scaled = [b / width for b, width in zip(coefficients, self.widths, strict=True)]
        scale = math.lcm(self.scale, *(b.denominator for b in scaled))
        products = self.rows @ np.array([int(b * scale) for b in scaled], dtype=object)
        defect = self.values[:, 0] * (scale // self.scale) - products[self.setting]
        return np.array([value / scale for value in defect.tolist()])

    def _merged(self, columns: list[int]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return the distinct rows of some columns with their unit counts and totals."""
        if len(columns) == len(self._every):
            return self.rows, self.counts, self.totals
        settings: dict[tuple[int, ...], list[int]] = {}
        for index, row in enumerate(map(tuple, self.rows[:, columns].tolist())):
            settings.setdefault(row, []).append(index)
        groups = settings.values()
        return (
            np.array(list(settings), dtype=object),
            np.array([self.counts[i].sum() for i in groups], dtype=object),
            np.array([self.totals[i].sum(axis=0) for i in groups], dtype=object),
        )

    def _explained(self, columns: list[int]) -> list[Span] | None:
        """Return the sum of squares of the fit on some columns, if it is within the limit."""
        rows, counts, totals = self._merged(columns)
        if len(rows) == len(columns):
            # The columns are independent, so they fit any mean at each of these settings.
            sums = [
                sum((Fraction(t**2, n) for t, n in zip(kind, counts, strict=True)), Fraction())
                for kind in totals.T.tolist()
            ]
        elif not self._affordable(columns):
            return None
        else:
            # A nested test puts its own columns last. The cached solution is in design order.
            rhs = rows.T @ totals
            if len(columns) == len(self._every):
                numerator, determinant = self.full
            else:
                result = solve_gram((rows.T * counts) @ rows, rhs)
                assert result is not None
                numerator, determinant = result
            sums = [Fraction(v, determinant) for v in (rhs * numerator).sum(axis=0).tolist()]
        return [Span(v, v) for v in sums]

    @cached_property
    def _residual_bounds(self) -> list[Span] | None:
        """Return the residual sum of squares, if it is within the work limit."""
        explained = self._explained(self._every)
        if explained is None:
            return None
        squares = (self.values * self.values).sum(axis=0).tolist()
        return [Span(t - e.high, t - e.low) for t, e in zip(squares, explained, strict=True)]

    @property
    def rounded(self) -> bool:
        """Whether the readings certainly do not fit exactly, as represented or as recorded.

        A fit reported without error can then owe a small difference to the same rounding.
        """
        return self.residual is not None and all(self.residual)

    @cached_property
    def residual(self) -> list[Fraction] | None:
        """Return exact sums only when the two limits coincide on every response."""
        bounds = self._residual_bounds
        if bounds is None or any(low != high for low, high in bounds):
            return None
        return [total.low for total in bounds]

    @property
    def _error(self) -> list[Span] | None:
        """Return the residual only when it is certainly positive."""
        return (
            self._residual_bounds
            if self._residual_bounds is not None and self._residual_bounds[0].low > 0
            else None
        )

    def _test(self, sums: list[Fraction], count: int, level: float) -> tuple[float, float]:
        """Return F and its tail for sums of squares in represented and recorded units."""
        assert self._residual_bounds is not None
        statistic, *recorded = [
            total * self.df / (error.high * count)
            for total, error in zip(sums, self._residual_bounds, strict=True)
            if error.high
        ]
        probability = float(stats.f.sf(float(statistic), count, self.df))
        if math.isclose(probability, level, rel_tol=RECHECK):
            # The series subtracts from one, so its digits only serve a tail of this size.
            probability = f_tail(statistic, count, self.df)
            if any(f_tail(value, count, self.df) == level for value in recorded):
                probability = level
        return float(statistic), probability

    def _added(self, reduced: list[int], added: list[int]) -> list[Span] | None:
        after = self._explained(reduced + added)
        before = None if after is None else self._explained(reduced)
        if before is None or after is None:
            return None
        return [Span(a.low - b.high, a.high - b.low) for a, b in zip(after, before, strict=True)]

    def term(
        self, reduced: list[int], added: list[int], level: float
    ) -> tuple[float, float, float] | None:
        """Test a term against the residual from the same calculation.

        Raises:
            OverflowError: The mean square is positive but rounds to zero.
        """
        if self._error is None or (sums := self._added(reduced, added)) is None:
            return None
        least = [max(total.low, Fraction()) for total in sums]
        if sums[0].high and not float(least[0] / (self.scale**2 * len(added))):
            raise OverflowError("term mean square underflows binary64")
        return float(least[0] / self.scale**2), *self._test(least, len(added), level)

    def at_floor(self, reduced: list[int], added: list[int], floor: float) -> Fraction | None:
        """Check projection length against the response floor before rounding the norm."""
        sums = self._added(reduced, added)
        if sums is None:
            return None
        if min(total.low for total in sums) <= (Fraction(floor) * self.scale) ** 2:
            return Fraction()
        return sums[0].low / self.scale**2

    def exact_sum(self, reduced: list[int], added: list[int]) -> Fraction:
        """Return a term's sum of squares in a fit without error.

        It is zero if the represented or the recorded readings give zero, if rounding can
        explain it, or if it needs a system that is too large.
        """
        sums = self._added(reduced, added)
        if sums is None or any(total.low <= 0 for total in sums) or self.rounded:
            return Fraction()
        return sums[0].low / self.scale**2

    def _contrast(self, c: np.ndarray, unit: Fraction) -> tuple[list[Span], Span]:
        """Return cᵀb for each response and its variance factor, in integer units."""
        adj, determinant = self.inverse
        variance = Fraction(int(c @ adj @ c), determinant)
        beta, denominator = self.full
        estimates = [Fraction(v, denominator) for v in (c @ beta).tolist()]
        return [Span(v, v) for v in estimates], Span(variance, variance)

    def _weights(self, row: Sequence[Fraction]) -> tuple[np.ndarray, Fraction]:
        """Clear a row's denominators. Return the unit of cᵀb on the response scale."""
        scale = math.lcm(*(v.denominator for v in row))
        c = np.array([int(v * scale) for v in row], dtype=object) * self.widths
        return c, Fraction(1, scale * self.scale)

    def equivalence(
        self,
        row: Sequence[Fraction],
        level: float,
        margins: tuple[float, float],
        *,
        log_scale: bool,
    ) -> tuple[float, float, float, float, bool] | None:
        """Evaluate both one-sided tests and their interval on the same unrounded contrast.

        Return nothing if the residual variance could be zero, or if the work limit leaves a
        reported endpoint undecided.
        """
        if (error := self._error) is None:
            return None
        c, scale = self._weights(row)
        estimates, variance = self._contrast(c, scale)
        squares = {v * e * scale**2 / self.df for v, e in zip(variance, error[0], strict=True)}
        results = [
            self._tost(estimate * scale, square, level, margins, log_scale=log_scale)
            for estimate, square in product(set(estimates[0]), squares)
        ]
        settled = [result for result in results if result is not None]
        if len(settled) < len(results) or len({(r[1], r[2], r[4]) for r in settled}) > 1:
            return None
        return max(settled, key=lambda result: result[3])

    def _tost(
        self,
        estimate: Fraction,
        squared_error: Fraction,
        level: float,
        margins: tuple[float, float],
        *,
        log_scale: bool,
    ) -> tuple[float, float, float, float, bool] | None:
        with localcontext(prec=50):
            error, _, low, high, settled = _interval(estimate, squared_error, self.df, 2 * level)
            if not settled:
                return None
            lower, upper = map(Decimal.from_float, margins)
            if log_scale:
                lower, upper = lower.ln(), upper.ln()
                value = _decimal(estimate)
                distance = max(lower - value, value - upper)
            else:
                distance = _decimal(max(Fraction(lower) - estimate, estimate - Fraction(upper)))
            statistic = distance / error
            probability = float(stats.t.cdf(float(statistic), self.df))
            if math.isclose(probability, level, rel_tol=RECHECK):
                square = statistic**2
                mass, _ = student_mass(square / (self.df + square), self.df)
                probability = float((1 - mass if statistic < 0 else 1 + mass) / 2)
            report = _ratio if log_scale else float
            ends = report(low), report(high)
            # The working digits need not separate an end from its bound. Compare after
            # rounding, which cannot move an end from its bound to strictly inside.
            inside = margins[0] < ends[0] and ends[1] < margins[1]
            return report(estimate), *ends, probability, inside

    def pointwise(
        self, row: Sequence[Fraction], level: float
    ) -> tuple[float, float, float, float, float, bool] | None:
        """Test cᵀβ = 0 using the same full-model mean square as a one-column term.

        Return nothing if the residual variance could be zero.
        """
        if (error := self._error) is None:
            return None
        c, scale = self._weights(row)
        estimates, variance = self._contrast(c, scale)
        least = [
            Fraction() if v.low <= 0 <= v.high else min(v.low**2, v.high**2) / variance.high
            for v in estimates
        ]
        probability = self._test(least, 1, level)[1]
        estimate = (estimates[0].low + estimates[0].high) / 2 * scale
        squared_error = variance.high * error[0].high * scale**2 / self.df
        *interval, _ = _interval(
            estimate, squared_error, self.df, level, contact=probability == level
        )
        deviation, width, low, high = map(float, interval)
        return float(estimate), deviation, width, low, high, probability < level
