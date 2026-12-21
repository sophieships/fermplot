"""Exact orthogonal projections for reference fits on small matrices.

Fraction preserves the binary value of a float and the decimal value of a string
or Decimal. Orthogonal columns stay unnormalized so all projections are rational.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction

type Scalar = float | int | str | Decimal
type Vector = tuple[Fraction, ...]


def _dot(a: Vector, b: Vector) -> Fraction:
    return sum((u * v for u, v in zip(a, b, strict=True)), Fraction(0))


@dataclass(frozen=True, slots=True)
class _Direction:
    values: Vector
    coefficients: Vector
    squared_norm: Fraction


def _basis(matrix: Sequence[Sequence[Scalar]]) -> list[_Direction]:
    if not len(matrix) or not len(matrix[0]):
        raise ValueError("Empty design matrix")
    basis: list[_Direction] = []
    for j, column in enumerate(zip(*matrix, strict=True)):
        values = tuple(map(Fraction, column))
        coefficients = tuple(Fraction(i == j) for i in range(len(matrix[0])))
        for axis in basis:
            weight = _dot(values, axis.values) / axis.squared_norm
            values = tuple(a - weight * b for a, b in zip(values, axis.values, strict=True))
            coefficients = tuple(
                a - weight * b for a, b in zip(coefficients, axis.coefficients, strict=True)
            )
        squared_norm = _dot(values, values)
        if not squared_norm:
            raise ValueError("Design matrix is rank deficient")
        basis.append(_Direction(values, coefficients, squared_norm))
    return basis


@dataclass(frozen=True, slots=True)
class HighPrecisionOLS:
    beta: Vector
    residuals: Vector
    leverage: Vector
    rss: Fraction
    sd: float
    df: int
    _axes: tuple[_Direction, ...]

    def estimate(self, row: Sequence[Scalar]) -> float:
        return float(_dot(tuple(map(Fraction, row)), self.beta))

    def covariance(self, left: Sequence[Scalar], right: Sequence[Scalar]) -> float:
        """Return the covariance of two fitted means for unit noise variance."""
        a, b = tuple(map(Fraction, left)), tuple(map(Fraction, right))
        return float(
            sum(
                _dot(a, axis.coefficients) * _dot(b, axis.coefficients) / axis.squared_norm
                for axis in self._axes
            )
        )


def fit_high_precision_ols(
    matrix: Sequence[Sequence[Scalar]], response: Sequence[Scalar]
) -> HighPrecisionOLS:
    """Fit by exact projections, rounding only the residual SD after a 60-digit square root."""
    axes = _basis(matrix)
    y = tuple(map(Fraction, response))
    df = len(y) - len(axes)
    if df <= 0:
        raise ValueError("No residual degrees of freedom")
    weights = tuple(_dot(axis.values, y) / axis.squared_norm for axis in axes)
    beta = tuple(
        _dot(weights, column) for column in zip(*(a.coefficients for a in axes), strict=True)
    )
    residuals = tuple(
        v - _dot(tuple(map(Fraction, row)), beta) for v, row in zip(y, matrix, strict=True)
    )
    rss = _dot(residuals, residuals)
    with localcontext() as ctx:
        ctx.prec = 60
        sd = (Decimal(rss.numerator) / (df * rss.denominator)).sqrt()
    return HighPrecisionOLS(
        beta=beta,
        residuals=residuals,
        leverage=tuple(
            sum((axis.values[i] ** 2 / axis.squared_norm for axis in axes), Fraction())
            for i in range(len(y))
        ),
        rss=rss,
        sd=float(sd),
        df=df,
        _axes=tuple(axes),
    )
