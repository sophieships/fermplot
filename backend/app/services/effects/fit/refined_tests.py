"""Term and contrast tests above the size limit of an exact elimination."""

import math
from collections.abc import Sequence
from fractions import Fraction
from functools import cached_property

import numpy as np

from app.services.effects.fit.lifted_equations import LiftedEquations
from app.services.effects.fit.measurements import StratumMeans, UnitMeans
from app.services.effects.fit.refinement import PrefixQR, UnrepresentableSum
from app.services.effects.fit.term_precision import BoundaryTest, Span

# Test statistics depend on products of two solution errors.
_LEAK = Fraction(1, 2**256)
# An error this small cannot change a sum of squares or an estimate that binary64 can hold.
_FLOOR = Fraction(1, 2**1104)

type Lifted = tuple[LiftedEquations, list[tuple[np.ndarray, int]]]


def _dot(left: Sequence[Fraction], right: Sequence[Fraction]) -> Fraction:
    return sum((a * b for a, b in zip(left, right, strict=True)), Fraction())


class RefinedTest(BoundaryTest):
    """Solve larger systems by lifting, or bound their solution past its work limit.

    The bounds come from refinement with exact residuals. The QR factors only propose
    corrections. The products Xᵀ(y − Xb) are exact, so each pass reduces the error of b by a
    large factor, and an omitted interaction of any size cancels before rounding. No value is
    replaced by a nearby simple fraction: a decision the bounds leave open stays open.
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

    def _lift(self, columns: list[int]) -> Lifted | None:
        """Solve for the coefficients of some columns exactly, within the work limit."""
        width = len(self._every)
        # A solve that fails costs the most. Do not repeat it for each interaction of a wide model.
        if 3 * width < 4 * len(columns) < 4 * width and self._solved is None:
            return None
        rows, counts, totals = self._merged(columns)
        equations, solutions = LiftedEquations(rows, counts), []
        for response in totals.T:
            solution = equations.solve(response, np.zeros(len(columns), dtype=object))
            if solution is None:
                return None
            solutions.append(solution)
        return equations, solutions

    @cached_property
    def _solved(self) -> Lifted | None:
        return self._lift(self._every)

    def _scaled_factors(self, columns: list[int]) -> tuple[PrefixQR, list[Fraction]]:
        """Factor columns of similar length, because a tiny code can overflow a coefficient."""
        x = self._x[:, columns]
        lengths = np.exp2(np.floor(np.log2(np.hypot.reduce(x, axis=0))))
        units = zip(self.widths[columns].tolist(), lengths.tolist(), strict=True)
        return PrefixQR(x / lengths), [width * Fraction(length) for width, length in units]

    @cached_property
    def _factors(self) -> tuple[PrefixQR, list[Fraction]]:
        return self._scaled_factors(self._every)

    def _refine(
        self, columns: list[int], products: np.ndarray, allowed: Fraction, leak: Fraction
    ) -> tuple[list[Fraction], list[Fraction], Fraction]:
        """Solve XᵀXb = products for the integer columns.

        Stop when the squared error of Xb is below the allowance and the leak times its
        squared length. Return b, the remaining gradient and a bound on the length of the error.

        Raises:
            UnrepresentableSum: The factors are too inaccurate to reduce the error.
        """
        rows, counts, _ = self._merged(columns)
        full = columns == self._every
        qr, units = self._factors if full else self._scaled_factors(columns)
        solution, previous = [Fraction()] * len(columns), None
        while True:
            scale = math.lcm(*(b.denominator for b in solution))
            fitted = rows @ np.array([int(b * scale) for b in solution], dtype=object)
            left = products * scale - rows.T @ (counts * fitted)
            gradient = [Fraction(v, scale) for v in left.tolist()]
            length, step = qr.correct([g / w for g, w in zip(gradient, units, strict=True)])
            if previous is None and leak:
                allowed = min(allowed, leak * length**2)
            if length**2 <= allowed:
                # Doubling covers the rounding of factors that passed the rank check.
                return solution, gradient, 2 * length
            if previous is not None and length > previous / 2:
                raise UnrepresentableSum
            previous = length
            solution = [b + s / w for b, s, w in zip(solution, step, units, strict=True)]

    def _solutions(
        self, columns: list[int]
    ) -> list[tuple[list[Fraction], list[Fraction], Fraction]]:
        allowed = min(self._leak * self._noise, _FLOOR * self.scale**2)
        products = self.rows[:, columns].T @ self.totals
        return [self._refine(columns, column, allowed, Fraction()) for column in products.T]

    @cached_property
    def _fitted(self) -> list[tuple[list[Fraction], list[Fraction], Fraction]]:
        return self._solutions(self._every)

    def _explained(self, columns: list[int]) -> list[Span] | None:
        explained = super()._explained(columns)
        if explained is not None:
            return explained
        if full := len(columns) == len(self._every):
            columns = self._every
        products = (self.rows[:, columns].T @ self.totals).T
        if (lifted := self._solved if full else self._lift(columns)) is not None:
            sums = [
                Fraction(int(column @ numerators), common)
                for column, (numerators, common) in zip(products, lifted[1], strict=True)
            ]
            return [Span(v, v) for v in sums]
        if not self._noise:
            return None
        spans = []
        for column, (solution, gradient, error) in zip(
            products.tolist(), self._fitted if full else self._solutions(columns), strict=True
        ):
            # At the exact solution b* this sum is ‖Xb*‖² − ‖X(b − b*)‖².
            value = _dot(solution, column) + _dot(solution, gradient)
            spans.append(Span(value, value + error**2))
        return spans

    def _contrast(self, c: np.ndarray, unit: Fraction) -> tuple[list[Span], Span]:
        if self.solvable:
            return super()._contrast(c, unit)
        if (lifted := self._solved) is not None:
            equations, solutions = lifted
            weights = equations.solve(np.zeros(len(self.rows), dtype=object), -c)
            if weights is not None:
                variance = Fraction(int(c @ weights[0]), weights[1])
                values = [Fraction(int(c @ b), common) for b, common in solutions]
                return [Span(v, v) for v in values], Span(variance, variance)
        allowed = _FLOOR / (unit * self.scale) ** 2
        solution, left, spread = self._refine(self._every, c, allowed, self._leak)
        variance = _dot(solution, c.tolist()) + _dot(solution, left)
        estimates = []
        for fitted, gradient, error in self._fitted:
            value = _dot(fitted, c.tolist()) + _dot(solution, gradient)
            estimates.append(Span(value - spread * error, value + spread * error))
        return estimates, Span(variance, variance + spread**2)
