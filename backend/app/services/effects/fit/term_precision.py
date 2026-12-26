"""High-precision checks of small, borderline F tests and pointwise contrasts."""

import math
from collections.abc import Sequence
from decimal import Decimal, getcontext, localcontext
from fractions import Fraction
from functools import cached_property, lru_cache

import numpy as np
from scipy import stats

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
# Forming a Gram matrix costs this many entries times the column count.
_MAX_ENTRIES = 2**15


def _beta_series(z: Decimal, exponent: Decimal, count: int) -> Decimal:
    """Evaluate the regularized incomplete beta function with an integer second shape."""
    total = term = Decimal(1)
    for i in range(1, count):
        term *= (exponent + i - 1) * (1 - z) / i
        total += term
    return z**exponent * total


def _atan(x: Decimal) -> Decimal:
    """Sum the alternating series after reducing the argument to at most √2 − 1."""
    step = -x * x
    angle = term = x
    k = 1
    while True:
        term *= step
        k += 2
        updated = angle + term / k
        if updated == angle:
            return angle
        angle = updated


@lru_cache(maxsize=8)
def _pi(digits: int) -> Decimal:
    with localcontext(prec=digits):
        return 16 * _atan(Decimal(1) / 5) - 4 * _atan(Decimal(1) / 239)


def _student_mass(z: Decimal, df: int) -> tuple[Decimal, Decimal]:
    """Return I_z(1/2, df/2) and the increment for raising the second shape by one."""
    if df % 2:
        pi = _pi(getcontext().prec)
        x = z.sqrt() / (1 + (1 - z).sqrt())
        total = 8 * _atan(x / (1 + (1 + x * x).sqrt())) / pi
        increment = 2 * (z * (1 - z)).sqrt() / pi
    else:
        total = z.sqrt()
        increment = total * (1 - z) / 2
    # DLMF 8.17.21. The increment is also 2 z (1 − z) / df times the density at z.
    for k in range(1 if df % 2 else 2, df, 2):
        total += increment
        increment *= (k + 1) * (1 - z) / (k + 2)
    return total, increment


@lru_cache(maxsize=128)
def _critical(df: int, level: float, digits: int) -> Decimal:
    """Invert the two-sided Student tail to the precision of the endpoint subtraction."""
    with localcontext(prec=digits + 10):
        target = 1 - Decimal(str(level))
        square = Decimal.from_float(float(stats.t.isf(level / 2, df))) ** 2
        z = square / (df + square)
        # Newton iteration doubles the accurate digits of the starting quantile.
        for _ in range(digits.bit_length()):
            mass, increment = _student_mass(z, df)
            z += (target - mass) * 2 * z * (1 - z) / (df * increment)
        return (df * z / (1 - z)).sqrt()


def _tail(statistic: Fraction, df1: int, df2: int) -> float:
    """Evaluate the F tail near the cutoff by finite incomplete beta recurrences."""
    with localcontext(prec=50):
        share = df2 / (df2 + df1 * statistic)
        if df1 % 2 and df2 % 2:
            z = Decimal(share.numerator) / share.denominator
            value, increment = _student_mass(z, df1)
            # Raise the first shape from 1/2 to df2/2 by the symmetric recurrence.
            increment *= df1
            for k in range(1, df2, 2):
                value -= increment
                increment *= (k + df1) * z / (k + 2)
            return float(value)
        if df1 % 2 == 0:
            exponent, count = Decimal(df2) / 2, df1 // 2
        else:
            share, exponent, count = 1 - share, Decimal(df1) / 2, df2 // 2
        z = Decimal(share.numerator) / share.denominator
        value = _beta_series(z, exponent, count)
        return float(value if df1 % 2 == 0 else 1 - value)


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


def _interval(
    estimate: Fraction, squared_error: Fraction, df: int, level: float, *, contact: bool = False
) -> tuple[Decimal, Endpoint, Endpoint, Endpoint]:
    """Keep exact midpoint ties and the smaller endpoint after severe cancellation."""
    exact = abs(estimate) if contact else _exact_width(squared_error, level) if df == 2 else None
    digits = 50
    while True:
        with localcontext(prec=digits):
            error = _decimal(squared_error).sqrt()
            if exact is not None:
                return error, exact, estimate - exact, estimate + exact
            value, width = _decimal(estimate), _critical(df, level, digits) * error
            low, high = value - width, value + width
            uncertainty = (abs(value) + width).scaleb(4 - digits)
            # At 700 digits cancellation across the whole binary64 range still leaves
            # room to round a subnormal endpoint of an interval near the largest float.
            if digits == 700 or (
                min(abs(low), abs(high)) >= width.scaleb(25 - digits)
                and not _near_midpoint(low, uncertainty)
                and not _near_midpoint(high, uncertainty)
            ):
                return error, width, low, high
            digits = min(digits * 2, 700)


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

    def solution(self, origin: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return the coefficients in two binary64 parts, and the residuals.

        The intercept is relative to an origin already subtracted from the response.
        """
        beta, determinant = self.full
        fitted = (self.rows @ beta[:, 0])[self.setting]
        left = self.values[:, 0] * determinant - fitted
        scale = determinant * self.scale
        coefficients = [Fraction(v, scale) for v in (beta[:, 0] * self.widths).tolist()]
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

    def _explained(self, columns: list[int]) -> list[Fraction] | None:
        """Return the sum of squares of the fit on some columns, if it is within the limit."""
        kinds = range(self.values.shape[1])
        # A nested test puts its own columns last. The cached coefficients are in design order.
        full = len(columns) == len(self._every)
        rows = self.rows if full else self.rows[:, columns]
        settings: dict[tuple[int, ...], list[int]] = {}
        for index, row in enumerate(map(tuple, rows.tolist())):
            settings.setdefault(row, []).append(index)
        if len(settings) == len(columns):
            # The columns are independent, so they fit any mean at each of these settings.
            groups = [(self.totals[i].sum(axis=0), self.counts[i].sum()) for i in settings.values()]
            return [sum((Fraction(t[k] ** 2, n) for t, n in groups), Fraction()) for k in kinds]
        if not self._affordable(columns):
            return None
        rhs = rows.T @ self.totals
        if full:
            numerator, determinant = self.full
        else:
            result = solve_gram((rows.T * self.counts) @ rows, rhs)
            assert result is not None
            numerator, determinant = result
        return [Fraction(v, determinant) for v in (rhs * numerator).sum(axis=0).tolist()]

    @cached_property
    def residual(self) -> list[Fraction] | None:
        """Return the exact residual sum of squares, if it is within the work limit."""
        explained = self._explained(self._every)
        if explained is None:
            return None
        squares = (self.values * self.values).sum(axis=0).tolist()
        return [t - e for t, e in zip(squares, explained, strict=True)]

    def _test(
        self, sums: list[Fraction], residual: list[Fraction], count: int, level: float
    ) -> tuple[float, float, float]:
        statistic = sums[0] * self.df / (residual[0] * count)
        probability = float(stats.f.sf(float(statistic), count, self.df))
        if math.isclose(probability, level, rel_tol=RECHECK):
            # The series subtracts from one, so its digits only serve a tail of this size.
            probability = _tail(statistic, count, self.df)
            if len(residual) == 2 and residual[1]:
                recorded = sums[1] * self.df / (residual[1] * count)
                if _tail(recorded, count, self.df) == level:
                    probability = level
        return float(sums[0] / self.scale**2), float(statistic), probability

    def _added(self, reduced: list[int], added: list[int]) -> list[Fraction] | None:
        before, after = self._explained(reduced), self._explained(reduced + added)
        if before is None or after is None:
            return None
        return [a - b for a, b in zip(after, before, strict=True)]

    def term(
        self, reduced: list[int], added: list[int], level: float, rss: float
    ) -> tuple[float, float, float] | None:
        """Test a term, with the fitted residual if the whole model is too large to solve."""
        sums = self._added(reduced, added)
        residual = self.residual
        if residual is None:
            residual = [Fraction(rss) * self.scale**2]
        if sums is None or not residual[0]:
            return None
        if sums[0] and not float(sums[0] / (self.scale**2 * len(added))):
            raise OverflowError("term mean square underflows binary64")
        return self._test(sums, residual, len(added), level)

    def at_floor(self, reduced: list[int], added: list[int], floor: float) -> Fraction | None:
        """Check projection length against the response floor before rounding the norm."""
        sums = self._added(reduced, added)
        if sums is None:
            return None
        if min(sums) <= (Fraction(floor) * self.scale) ** 2:
            return Fraction()
        return sums[0] / self.scale**2

    def _contrast(self, row: Sequence[Fraction]) -> tuple[list[Fraction], Fraction, Fraction]:
        scale = math.lcm(*(v.denominator for v in row))
        c = np.array([int(v * scale) for v in row], dtype=object) * self.widths
        adj, determinant = self.inverse
        variance = Fraction(int(c @ adj @ c), determinant)
        beta, denominator = self.full
        estimates = [Fraction(v, denominator) for v in (c @ beta).tolist()]
        return estimates, variance, Fraction(1, scale * self.scale)

    def equivalence(
        self,
        row: Sequence[Fraction],
        level: float,
        margins: tuple[float, float],
        *,
        log_scale: bool,
    ) -> tuple[float, float, float, float, bool] | None:
        """Evaluate both one-sided tests and their interval on the same unrounded contrast.

        Return nothing without a positive residual variance within the work limit.
        """
        if not self.solvable or self.residual is None or not self.residual[0]:
            return None
        estimates, variance, scale = self._contrast(row)
        estimate = estimates[0] * scale
        squared_error = variance * self.residual[0] * scale**2 / self.df
        with localcontext(prec=50):
            error, _, low, high = _interval(estimate, squared_error, self.df, 2 * level)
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
                mass, _ = _student_mass(square / (self.df + square), self.df)
                probability = float((1 - mass if statistic < 0 else 1 + mass) / 2)
            inside = lower < low and high < upper
            report = _ratio if log_scale else float
            return report(estimate), report(low), report(high), probability, inside

    def pointwise(
        self, row: Sequence[Fraction], level: float
    ) -> tuple[float, float, float, float, float, bool] | None:
        """Test cᵀβ = 0 using the same full-model mean square as a one-column term.

        Return nothing without a positive residual variance within the work limit.
        """
        if not self.solvable or self.residual is None or not self.residual[0]:
            return None
        estimates, variance, scale = self._contrast(row)
        sums = [v * v / variance for v in estimates]
        probability = self._test(sums, self.residual, 1, level)[2]
        estimate = estimates[0] * scale
        squared_error = variance * self.residual[0] * scale**2 / self.df
        error, width, low, high = _interval(
            estimate, squared_error, self.df, level, contact=probability == level
        )
        return (
            float(estimate),
            float(error),
            float(width),
            float(low),
            float(high),
            probability < level,
        )
