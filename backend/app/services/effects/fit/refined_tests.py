"""Term and contrast tests above the size limit of an exact elimination."""

import math
from collections.abc import Sequence
from fractions import Fraction
from functools import cached_property

import numpy as np

from app.services.effects.fit.measurements import StratumMeans, UnitMeans
from app.services.effects.fit.refinement import PrefixQR, UnrepresentableSum
from app.services.effects.fit.term_precision import BoundaryTest

# Test statistics depend on products of two solution errors.
_LEAK = Fraction(1, 2**256)


def _nearest(value: Fraction, squared_error: Fraction) -> Fraction:
    """Return a simple fraction within the error, so that zero and exact contact stay exact."""
    simple = value.limit_denominator(2**64)
    return simple if (simple - value) ** 2 <= squared_error else value


def _dot(left: Sequence[Fraction], right: Sequence[Fraction]) -> Fraction:
    return sum((a * b for a, b in zip(left, right, strict=True)), Fraction())


class RefinedTest(BoundaryTest):
    """Refine larger systems with exact residuals instead of eliminating them.

    The QR factors only propose corrections. The products Xᵀ(y − Xb) are exact, so each pass
    reduces the error of b by a large factor, and an omitted interaction of any size cancels
    before rounding. The stopping rule compares the error with the residual of the full model,
    which must be positive.
    """

    def __init__(
        self,
        x: np.ndarray,
        y: np.ndarray,
        means: UnitMeans | StratumMeans | None,
        df: int,
        rss: float,
    ) -> None:
        super().__init__(x, y, means, df)
        self._x = x
        self._noise = Fraction(rss) * self.scale**2
        # A large error bar can cancel all but a single step in an input. Resolve that
        # step as well as the residual norm, even for a subnormal reading beside 2¹¹⁰.
        self._leak = _LEAK / max(1, self._noise)
        self._error = 64 * self._leak

    @cached_property
    def solvable(self) -> bool:
        return bool(self._noise) or self._affordable(self._every)

    @cached_property
    def _factors(self) -> PrefixQR:
        return PrefixQR(self._x)

    def _refine(
        self, columns: list[int], products: np.ndarray, allowed: Fraction | None = None
    ) -> tuple[list[Fraction], list[Fraction]]:
        """Solve XᵀXb = products for the integer columns. Return b and the remaining gradient.

        Without an allowed squared error, use one relative to the squared length of Xb.

        Raises:
            UnrepresentableSum: The factors are too inaccurate to reduce the error.
        """
        rows, widths = self.rows[:, columns], self.widths[columns].tolist()
        qr = self._factors if columns == self._every else PrefixQR(self._x[:, columns])
        solution, previous = [Fraction()] * len(columns), None
        while True:
            scale = math.lcm(*(b.denominator for b in solution))
            fitted = rows @ np.array([int(b * scale) for b in solution], dtype=object)
            left = products * scale - rows.T @ (self.counts * fitted)
            gradient = [Fraction(v, scale) for v in left.tolist()]
            length, step = qr.correct([g / w for g, w in zip(gradient, widths, strict=True)])
            if allowed is None:
                allowed = self._leak * length**2
            if length**2 <= allowed:
                return solution, gradient
            if previous is not None and length > previous / 2:
                raise UnrepresentableSum
            previous = length
            solution = [b + s / w for b, s, w in zip(solution, step, widths, strict=True)]

    def _solutions(self, columns: list[int]) -> list[tuple[list[Fraction], list[Fraction]]]:
        products = self.rows[:, columns].T @ self.totals
        return [self._refine(columns, column, self._leak * self._noise) for column in products.T]

    @cached_property
    def _fitted(self) -> list[tuple[list[Fraction], list[Fraction]]]:
        return self._solutions(self._every)

    def _explained(self, columns: list[int]) -> list[Fraction] | None:
        explained = super()._explained(columns)
        if explained is not None or not self._noise:
            return explained
        full = len(columns) == len(self._every)
        columns = self._every if full else columns
        products = (self.rows[:, columns].T @ self.totals).T.tolist()
        solutions = self._fitted if full else self._solutions(columns)
        # At the exact solution b* this sum is ‖Xb*‖² − ‖X(b − b*)‖².
        return [
            _dot(solution, column) + _dot(solution, gradient)
            for column, (solution, gradient) in zip(products, solutions, strict=True)
        ]

    def _settled(self, sums: list[Fraction] | None) -> list[Fraction] | None:
        if sums is None or self._affordable(self._every):
            return sums
        return [_nearest(value, (self._error * self._noise) ** 2) for value in sums]

    @cached_property
    def residual(self) -> list[Fraction] | None:
        return self._settled(super().residual)

    def _added(self, reduced: list[int], added: list[int]) -> list[Fraction] | None:
        return self._settled(super()._added(reduced, added))

    def _contrast(self, row: Sequence[Fraction]) -> tuple[list[Fraction], Fraction, Fraction]:
        if self._affordable(self._every):
            return super()._contrast(row)
        scale = math.lcm(*(v.denominator for v in row))
        c = np.array([int(v * scale) for v in row], dtype=object) * self.widths
        weights, left = self._refine(self._every, c)
        variance = _dot(weights, c.tolist()) + _dot(weights, left)
        variance = _nearest(variance, (self._error * variance) ** 2)
        error = self._error**2 * self._noise * variance
        estimates = [
            _nearest(_dot(solution, c.tolist()) + _dot(weights, gradient), error)
            for solution, gradient in self._fitted
        ]
        return estimates, variance, Fraction(1, scale * self.scale)
