"""High-precision checks of small, borderline F tests and pointwise contrasts."""

import math
from collections.abc import Sequence
from fractions import Fraction
from functools import cached_property

import numpy as np

from app.services.effects.fit.measurements import StratumMeans, UnitMeans, centered_parts
from app.services.exact_design import (
    GRAM_BITS,
    adjugate,
    gram_bits,
    integer_columns,
)

# Forming a Gram matrix costs this many entries times the column count.
_MAX_ENTRIES = 2**15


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

    @classmethod
    def for_fit(
        cls, x: np.ndarray, y: np.ndarray, means: UnitMeans | StratumMeans | None, df: int
    ) -> "BoundaryTest | None":
        """Return a check that can solve the whole model, or nothing if that is too much work."""
        test = cls(x, y, means, df)
        return test if test.solvable else None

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
