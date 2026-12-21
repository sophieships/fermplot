"""Least-squares inference for Effects on the selected model's columns."""

import math
from dataclasses import dataclass

import numpy as np
from scipy import optimize, stats
from scipy.linalg import solve_triangular

from app.core.study_levels import FactorStratum
from app.services.effects.fit.design import EffectsDesign

LEVERAGE_ONE = 1e-9
ROUNDING = 1e-12
RANK_RELATIVE_TOLERANCE = 1e-12


@dataclass(frozen=True, slots=True)
class TermTest:
    """One term against the model without it and without the terms that contain it.

    ``factors`` is empty for the block. The denominator is the full model's residual.
    """

    factors: tuple[str, ...]
    sum_of_squares: float
    numerator_df: int
    denominator_df: int
    f_statistic: float
    p_value: float
    resolved: bool
    error_stratum: FactorStratum | None = None
    exact: bool = False


def _projection(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    q, _ = np.linalg.qr(x)
    return q @ (q.T @ y)


def unsupported_term(matrix: np.ndarray, ends: list[int]) -> int | None:
    """Return the first term whose column prefix lacks rank or residual degrees of freedom."""
    for index, end in enumerate(ends):
        if end == 0:
            continue
        if matrix.shape[0] <= end:
            return index
        prefix = matrix[:, :end]
        norms = np.linalg.norm(prefix, axis=0)
        if np.any(norms == 0):
            return index
        singular_values = np.linalg.svd(prefix / norms, compute_uv=False)
        if singular_values[-1] <= RANK_RELATIVE_TOLERANCE * singular_values[0]:
            return index
    return None


class EffectsOLS:
    """A QR fit with intervals, nested term tests, and residual diagnostics."""

    def __init__(self, x: np.ndarray, y: np.ndarray, *, log_scale: bool, test_level: float) -> None:
        self.x, self.y = x, y
        q, r = np.linalg.qr(x)
        self.beta = solve_triangular(r, q.T @ y)
        self.r_inv = solve_triangular(r, np.eye(r.shape[0]))
        # The ratio of rounding errors from two exact fits would read as a test statistic.
        self.floor = ROUNDING * float(np.linalg.norm(y)) / math.sqrt(len(y))
        residuals = y - q @ (q.T @ y)
        rss = self.sum_of_squares(residuals)
        self.residuals = residuals if rss > 0 else np.zeros_like(residuals)
        self.leverage = np.sum(q * q, axis=1)
        self.df = x.shape[0] - x.shape[1]
        self.rss = rss
        self.sd = math.sqrt(self.rss / self.df)
        self.test_level = test_level
        self.critical = float(stats.t.isf(test_level / 2, self.df))
        self.log_scale = log_scale
        self.back = math.exp if log_scale else float

    def sum_of_squares(self, values: np.ndarray) -> float:
        """Apply the response-relative RMS floor to a sum of squares."""
        total = float(values @ values)
        return total if total > len(values) * self.floor**2 else 0.0

    def estimate(self, row: np.ndarray) -> tuple[float, float]:
        """Return the estimate and its standard error on the analysis scale."""
        value = float(row @ self.beta)
        error = self.sd * float(np.linalg.norm(self.r_inv.T @ row))
        return (value if abs(value) > self.floor else 0.0), error

    def prediction_leverage(self, row: np.ndarray) -> float:
        """Return the leverage of a prediction row."""
        weights = row @ self.r_inv
        # BLAS dot products can overflow without triggering NumPy's error handling.
        return float(np.sum(np.square(weights)))

    def interval(self, row: np.ndarray) -> tuple[float, float, float]:
        """Return the point estimate and pointwise interval on the reported scale."""
        value, error = self.estimate(row)
        width = self.critical * error
        return self.back(value), self.back(value - width), self.back(value + width)

    def standardized(self, index: int) -> float | None:
        """Return the internally standardized residual when it is defined."""
        # A unit alone in a cell a term needs has leverage one and a zero residual by
        # construction; dividing rounding error by rounding error would flag it.
        spare = 1.0 - float(self.leverage[index])
        if self.sd == 0 or spare <= LEVERAGE_ONE:
            return None
        return float(self.residuals[index]) / (self.sd * math.sqrt(spare))

    def deleted_residual_sum_of_squares(self, index: int) -> float:
        """Refit without one unit and return the residual sum of squares."""
        kept = np.arange(len(self.y)) != index
        responses = self.y[kept]
        residuals = responses - _projection(self.x[kept], responses)
        return float(residuals @ residuals)

    def detectable_multiplier(self, power: float, critical: float) -> float:
        """Return the effect per standard error detected at the requested power."""
        if critical == self.critical and power == self.test_level:
            return 0.0

        def shortfall(delta: float) -> float:
            return (
                float(
                    stats.nct.sf(critical, self.df, delta) + stats.nct.sf(critical, self.df, -delta)
                )
                - power
            )

        upper = 1.0
        while shortfall(upper) < 0:
            upper *= 2
        return optimize.brentq(shortfall, 0.0, upper, xtol=1e-13)

    def nested_test(
        self, reduced: list[int], added: list[int], error: "EffectsOLS | None" = None
    ) -> tuple[float, float, float]:
        """Return a term's sum of squares, F statistic, and p-value."""
        augmented = sorted(reduced + added)
        change = _projection(self.x[:, augmented], self.y) - _projection(self.x[:, reduced], self.y)
        sum_of_squares = self.sum_of_squares(change)
        error = self if error is None else error
        mean_error = error.rss / error.df
        if mean_error > 0:
            statistic = sum_of_squares / len(added) / mean_error
        else:
            statistic = math.inf if sum_of_squares > 0 else 0.0
        return sum_of_squares, statistic, float(stats.f.sf(statistic, len(added), error.df))


def term_tests(
    design: EffectsDesign,
    fit: EffectsOLS,
    *,
    whole: EffectsOLS | None = None,
    whole_factors: frozenset[str] = frozenset(),
) -> tuple[TermTest, ...]:
    """Test each term after excluding its strict monomial multiples."""
    tests = []
    for index, term in enumerate(design.terms):
        reduced = [0] + [
            column
            for other_index, other in enumerate(design.powers)
            if not design.powers[index] <= other
            for column in design.columns(other_index)
        ]
        columns = design.columns(index)
        names = design.names(term)
        error = whole if whole is not None and whole_factors.issuperset(names) else fit
        stratum: FactorStratum | None = None
        if whole is not None:
            stratum = "sub_plot" if error is fit else "whole_plot"
        sum_of_squares, f_statistic, p_value = fit.nested_test(reduced, columns, error)
        tests.append(
            TermTest(
                factors=names,
                sum_of_squares=sum_of_squares,
                numerator_df=len(columns),
                denominator_df=error.df,
                f_statistic=f_statistic,
                p_value=p_value,
                resolved=p_value < fit.test_level,
                error_stratum=stratum,
                exact=error.rss == 0,
            )
        )
    return tuple(tests)
