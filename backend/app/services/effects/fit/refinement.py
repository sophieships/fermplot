"""Factor a design and refine its least-squares residual beyond binary64."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

import numpy as np
from scipy.linalg import solve_triangular

from app.services.effects.fit.measurements import (
    StratumMeans,
    UnitMeans,
    centered_parts,
    response_floor,
)
from app.services.effects.fit.replicate_cycles import Replicates
from app.services.effects.fit.term_precision import BoundaryTest

ROUNDING = 1e-12
# Losing more than 52 of the two-part response's 106 bits can round a
# residual differently when the same observations enter QR in another order.
RESIDUAL_RESOLUTION = math.ulp(1.0)


class PrefixQR:
    """Factor a model and its column prefixes with a stable projection basis."""

    def __init__(self, x: np.ndarray, *, full_rounding: float | None = None) -> None:
        self.q, self.r = np.linalg.qr(x)
        # Removing columns cannot increase the normalized condition number.
        self.rounding = ROUNDING
        if full_rounding != ROUNDING:
            scaled = self.r / np.hypot.reduce(self.r, axis=0)
            self.rounding = max(ROUNDING, float(np.finfo(float).eps * np.linalg.cond(scaled)))
        self.transform = None
        if self.rounding > ROUNDING:
            # QR can rotate a weak column out of the model space by ε times the
            # condition number. X R⁻¹ has the same prefix spaces as X and nearly
            # orthonormal columns, provided the products survive cancellation.
            self.transform = solve_triangular(self.r, np.eye(self.r.shape[0]))
            columns = self.transform.T.tolist()
            conditioned = [[math.sumprod(row, col) for col in columns] for row in x.tolist()]
            self.q, self.r = np.linalg.qr(conditioned)

    def solve(self, rhs: np.ndarray) -> np.ndarray:
        """Solve for coefficients in the original columns of a model prefix."""
        n = len(rhs)
        if not np.isfinite(rhs).all():
            raise UnrepresentableSum
        solution = solve_triangular(self.r[:n, :n], rhs)
        if self.transform is not None:
            solution = self.transform[:n, :n] @ solution
        if not np.isfinite(solution).all():
            raise UnrepresentableSum
        return solution

    def project(self, products: Sequence[Fraction]) -> np.ndarray:
        """Project a vector given its exact products with the original columns."""
        if self.transform is not None:
            products = [
                sum((Fraction(a) * b for a, b in zip(col, products, strict=True)), Fraction())
                for col in self.transform.T.tolist()
            ]
        return solve_triangular(self.r, np.array([float(v) for v in products]), trans="T")


@dataclass(frozen=True, slots=True)
class ResponseRounding:
    floor: float
    conversion: np.ndarray | None
    low: np.ndarray | None = None
    replicates: Replicates | None = None
    constant: bool = False
    means: UnitMeans | StratumMeans | None = None

    @property
    def variation(self) -> bool:
        return self.replicates is not None and self.replicates.variation


def vector_norm(values: np.ndarray) -> float:
    """Compare lengths without overflowing or underflowing their squares."""
    norm = math.hypot(*values.tolist())
    if not math.isfinite(norm):
        raise UnrepresentableSum
    return norm


class UnrepresentableSum(ArithmeticError):
    """A projection, coefficient, sum of squares or mean square is outside binary64 range."""


def response_rounding(
    x: np.ndarray,
    y: np.ndarray,
    origin: float | None,
    means: UnitMeans | StratumMeans | None = None,
    replicates: Replicates | None = None,
) -> ResponseRounding:
    """Keep the centered tolerance separate from rounding of recorded decimals.

    Pass no origin when the values are not differences between recorded readings.
    """
    centered = vector_norm(y - y.mean())
    if means is not None:
        floor = response_floor(x, y, centered, means.spacing)
        constant = math.isinf(means.spacing) and bool(np.all(y == y[0]))
        return ResponseRounding(floor, means.conversion, means.low, replicates, constant, means)
    spacing = float(np.diff(np.unique(y)).min(initial=math.inf))
    floor = response_floor(x, y, centered, spacing)
    if origin is None or centered == 0:
        return ResponseRounding(floor, None)
    # A grouped mean can contain a fractional step lost on restoring the origin.
    readings = y + origin
    if not np.array_equal(readings - origin, y):
        return ResponseRounding(floor, None)
    change = np.array([float(Decimal(str(v)) - Decimal.from_float(v)) for v in readings.tolist()])
    if not 0 < vector_norm(change) <= spacing / 4:
        return ResponseRounding(floor, None)
    return ResponseRounding(floor, change)


def refine_defect(
    engine: BoundaryTest,
    qr: PrefixQR,
    parts: Sequence[np.ndarray],
    response: ResponseRounding,
) -> tuple[list[Fraction], np.ndarray]:
    """Recover a small residual when the normal equations exceed the solve budget.

    The coefficients keep every digit, relative to the response origin. Two binary64 parts
    can be too short for coefficients that cancel far above the residual.

    Raises:
        UnrepresentableSum: The defect does not fall to the size of the residual.
    """
    origin = 0.0 if response.means is None else response.means.origin
    floor = 0.0 if response.variation else response.floor
    q = qr.q[:, : len(parts[0])]
    coefficients = [sum(map(Fraction, column), Fraction()) for column in zip(*parts, strict=True)]
    coefficients[0] += Fraction(origin)
    for _ in range(16):
        defect = engine.defect(coefficients)
        projected = q.T @ defect
        correction = qr.solve(projected)
        residuals = defect - q @ projected
        for j, value in enumerate(correction.tolist()):
            coefficients[j] += Fraction(value)
        if vector_norm(projected) <= max(floor, vector_norm(residuals)):
            coefficients[0] -= Fraction(origin)
            return coefficients, residuals
    raise UnrepresentableSum


def refine_projection(
    engine: BoundaryTest,
    qr: PrefixQR,
    columns: list[int],
    parts: Sequence[np.ndarray],
    response: ResponseRounding,
) -> np.ndarray:
    """Project the residual of a fit on the leading columns onto the rest, at any system size.

    The products of a large omitted interaction with these columns cancel exactly in Xᵀd.
    In Qᵀd they leave a rounding error in proportion to the interaction.
    """
    rows, widths = engine.rows[:, columns], engine.widths[columns].tolist()
    coefficients = [sum(map(Fraction, column), Fraction()) for column in zip(*parts, strict=True)]
    if response.means is not None:
        coefficients[0] += Fraction(response.means.origin)
    scaled = [b / width for b, width in zip(coefficients, widths, strict=False)]
    scale = math.lcm(engine.scale, *(b.denominator for b in scaled))
    fitted = rows[:, : len(scaled)] @ np.array([int(b * scale) for b in scaled], dtype=object)
    totals = engine.totals[:, 0] * (scale // engine.scale) - engine.counts * fitted
    products = (rows.T @ totals).tolist()
    projection = qr.project([Fraction(v, scale * w) for v, w in zip(products, widths, strict=True)])
    return projection[len(scaled) :]


def refine(
    x: np.ndarray,
    y: np.ndarray,
    qr: PrefixQR,
    response: ResponseRounding,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Refine a QR solution until the defect measures the residual or input rounding."""
    # Identical group means can differ from the reading origin. Their spread
    # is zero, so no relative tolerance can hide a spurious fitted slope.
    if response.constant and np.all(x[:, 0] == 1):
        assert response.low is not None
        beta, correction = np.zeros((2, x.shape[1]))
        beta[0], correction[0] = y[0], response.low[0]
        return beta, correction, np.zeros_like(y), 0.0
    q = qr.q[:, : x.shape[1]]
    parts = [qr.solve(q.T @ y)]
    weights = [1.0, *(-parts[0]).tolist()]
    rows = x.tolist()
    readings = [[v] for v in y.tolist()]
    if response.low is not None and response.low.any():
        weights.insert(0, 1.0)
        readings = [list(pair) for pair in zip(y.tolist(), response.low.tolist(), strict=True)]
    while True:
        # Keep every correction separate. Rounding back to a large coefficient
        # before the dot product loses a small departure along a weak direction.
        defect = np.array(
            [
                math.sumprod(weights, [*value, *row * len(parts)])
                for value, row in zip(readings, rows, strict=True)
            ]
        )
        projected = q.T @ defect
        correction = qr.solve(projected)
        residuals = defect - q @ projected
        defect_norm = vector_norm(defect)
        residual_norm = vector_norm(residuals)
        size = vector_norm(projected)
        if (
            size <= residual_norm
            or len(parts) == 5
            or (size <= response.floor and not response.variation)
        ):
            break
        parts.append(correction)
        weights.extend((-correction).tolist())
    exact: tuple[np.ndarray, np.ndarray] | None = None
    smallest = RESIDUAL_RESOLUTION * vector_norm(y)
    if size > max(residual_norm, response.floor) or (
        residual_norm < smallest
        and (
            response.variation
            or residual_norm > response.floor
            or response.floor < RESIDUAL_RESOLUTION * vector_norm(y - y.mean())
        )
    ):
        # Five corrections cannot reach this residual, or its digits are lost in the response.
        engine = BoundaryTest(x, y, response.means, x.shape[0] - x.shape[1])
        try:
            if engine.solvable:
                origin = 0.0 if response.means is None else response.means.origin
                beta, remainder, residuals = engine.solution(origin)
            else:
                coefficients, residuals = refine_defect(engine, qr, parts, response)
                beta, remainder = centered_parts(coefficients, Fraction())
        except OverflowError as exc:
            raise UnrepresentableSum from exc
        exact = beta, remainder
        defect_norm = residual_norm = vector_norm(residuals)
    tolerance = max(response.floor, ROUNDING * defect_norm)
    change = response.conversion
    if (
        residual_norm <= tolerance
        or (
            change is not None
            and vector_norm(residuals + (change - q @ (q.T @ change))) <= tolerance
        )
    ) and not response.variation:
        residuals.fill(0.0)
    if exact is not None:
        return *exact, residuals, defect_norm
    if len(parts) == 1:
        return parts[0], correction, residuals, defect_norm
    columns = np.column_stack([*parts, correction]).tolist()
    beta = np.array([math.fsum(terms) for terms in columns])
    remainder = np.array(
        [math.fsum([*terms, -b]) for terms, b in zip(columns, beta.tolist(), strict=True)]
    )
    return beta, remainder, residuals, defect_norm
