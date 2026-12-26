"""Least-squares inference for Effects on the selected model's columns."""

import math
from collections.abc import Sequence
from fractions import Fraction
from functools import cached_property

import numpy as np
from scipy import optimize, stats

from app.services.effects.fit.design import binary_weights
from app.services.effects.fit.measurements import (
    StratumMeans,
    UnitMeans,
    reported_exp,
    response_origin,
)
from app.services.effects.fit.refinement import (
    ROUNDING,
    PrefixQR,
    UnrepresentableSum,
    refine,
    refine_defect,
    refine_projection,
    response_rounding,
    vector_norm,
)
from app.services.effects.fit.replicate_cycles import Replicates
from app.services.effects.fit.term_precision import RECHECK, BoundaryTest

LEVERAGE_ONE = 1e-9
RANK_RELATIVE_TOLERANCE = 1e-12


def _squares(values: np.ndarray, df: int = 1) -> tuple[float, float]:
    """Return the reported sum and the root mean square before subnormal rounding."""
    terms = values.tolist()
    total = math.sumprod(terms, terms)
    if not math.isfinite(total):
        raise UnrepresentableSum
    if total < df * 2.0**-1022 and any(terms):
        # A rounded subnormal can move a term across its cutoff, even if it stays positive.
        length = math.hypot(*terms)
        root = length / math.sqrt(df)
        if root * root == 0:
            raise UnrepresentableSum
        return length * length, root
    return total, math.sqrt(total / df)


def unsupported_term(matrix: np.ndarray, ends: list[int]) -> int | None:
    """Return the first term whose column prefix lacks rank or residual degrees of freedom."""
    for index, end in enumerate(ends):
        if matrix.shape[0] <= end:
            return index
        prefix = matrix[:, :end]
        norms = np.hypot.reduce(prefix, axis=0)
        if np.any(norms == 0):
            return index
        singular_values = np.linalg.svd(prefix / norms, compute_uv=False)
        if singular_values[-1] <= RANK_RELATIVE_TOLERANCE * singular_values[0]:
            return index
    return None


class EffectsOLS:
    """A QR fit with intervals, nested term tests, and residual diagnostics."""

    def __init__(
        self,
        x: np.ndarray,
        y: np.ndarray,
        *,
        log_scale: bool,
        test_level: float,
        origin: float | None = None,
        means: UnitMeans | StratumMeans | None = None,
        replicates: Replicates | None = None,
        residual_df: int | None = None,
    ) -> None:
        """Fit analysis values, or differences already taken from a supplied origin."""
        self.x = x
        has_intercept = bool(np.all(x[:, 0] == 1))
        if origin is None:
            origin = response_origin(y) if has_intercept else 0.0
            y = y - origin
        self.origin, self.y = origin, y
        qr = PrefixQR(x)
        self._rounding = qr.rounding
        self.means = means if isinstance(means, UnitMeans) else None
        self._response_rounding = response_rounding(
            x, y, origin if has_intercept and not log_scale else None, means, replicates
        )
        self._base, self._correction, self.residuals, defect_norm = refine(
            x, y, qr, self._response_rounding
        )
        self.beta = self._base + self._correction
        self.beta[0] += origin
        self.r_inv = qr.solve(np.eye(x.shape[1]))
        # The norm of each row of R⁻¹ converts a residual tolerance into coefficient units.
        # Split-plot variance weights change by stratum, but this correction does not.
        sensitivity = np.linalg.norm(self.r_inv, axis=1)
        self._precision = ROUNDING * defect_norm * sensitivity
        # An exact fit can resolve a numerical zero as an effect. Keep this guard
        # off prediction rows: a small coordinate can produce a genuine tiny mean.
        change = self._response_rounding.conversion
        self._exact_contrast_guard = (
            max(self._response_rounding.floor, ROUNDING * defect_norm) * sensitivity,
            None if change is None else qr.solve(qr.q.T @ change),
        )
        self.floor = ROUNDING * vector_norm(y - y.mean()) / math.sqrt(len(y))
        self.leverage = np.sum(qr.q * qr.q, axis=1)
        self.df = x.shape[0] - x.shape[1] if residual_df is None else residual_df
        self.rss, self.sd = _squares(self.residuals, self.df)
        self.test_level = test_level
        self.critical = float(stats.t.isf(test_level / 2, self.df))
        self.log_scale = log_scale
        self.back = reported_exp if log_scale else float

    def sum_of_squares(self, values: np.ndarray, source: np.ndarray) -> float:
        """Suppress projection noise relative to the vector being projected."""
        return _squares(values)[0] if vector_norm(values) > ROUNDING * vector_norm(source) else 0.0

    def centered_estimate(self, row: np.ndarray, low: np.ndarray | None = None) -> float:
        """Evaluate a row before restoring the response origin.

        ``low`` is what rounding removed from the row. Large coefficients that cancel
        across thirds would otherwise leave their rounding as the estimate.
        """
        # Apply the correction to this contrast before rounding back to one number.
        # Adding it to each coefficient first can erase a small difference between levels.
        weights, base = row.tolist(), self._base.tolist()
        value = math.sumprod(weights, base)
        parts, coefficients = weights, self._correction.tolist()
        if low is not None:
            parts, coefficients = [*parts, *low.tolist()], [*coefficients, *base]
        estimate = value + math.sumprod(parts, coefficients)
        near = row[0] == 0 and self.sd and abs(estimate) <= abs(row) @ self._precision
        if near and self._rounding > ROUNDING:
            lost = np.zeros_like(row) if low is None else low
            exact = [Fraction(a) + Fraction(b) for a, b in zip(weights, lost.tolist(), strict=True)]
            return float(self.refined_estimate(exact))
        return 0.0 if self.rounds_to_zero(row, estimate) else estimate

    def rounds_to_zero(self, row: np.ndarray, estimate: float) -> bool:
        """Whether only rounding separates a centered estimate from zero."""
        if row[0] != 0:
            return bool(abs(estimate) <= abs(row) @ self._precision)
        if self.sd:
            # Errors in two coefficients can cancel in their difference. Adding up a tolerance
            # for each can exceed the standard error, and depends on the reference level.
            return abs(estimate) <= ROUNDING * math.sqrt(self.df) * self.standard_error(row)
        precision, change = self._exact_contrast_guard
        threshold = abs(row) @ precision
        if abs(estimate) <= threshold:
            return True
        return change is not None and bool(abs(estimate + row @ change) <= threshold)

    @cached_property
    def _refined(self) -> list[Fraction]:
        """Keep every digit of the coefficients. Two binary64 parts lose a mean of 1 beside 2¹¹⁰."""
        parts = self._base, self._correction
        return refine_defect(self.boundary, PrefixQR(self.x), parts, self._response_rounding)[0]

    def refined_estimate(self, row: Sequence[Fraction]) -> Fraction:
        """Evaluate an exact row without an elimination, for systems too large to solve.

        One exact sum lets large coefficients cancel. `refinement_error` bounds what remains.
        """
        value = sum((a * b for a, b in zip(row, self._refined, strict=True) if a), Fraction())
        if self.rounds_to_zero(binary_weights(row)[0], float(value)):
            value = Fraction()
        return value + row[0] * Fraction(self.origin)

    def refinement_error(self, error: float) -> float:
        """Bound the rounding of a refined estimate and its interval from its standard error."""
        return self._rounding * (math.sqrt(self.df) + self.critical) * error

    @property
    def centered_weights(self) -> np.ndarray:
        """Return the base, correction and absolute-row tolerance weights for enclosure."""
        weights = np.stack((self._base, self._correction, self._precision))
        weights.setflags(write=False)
        return weights

    def standard_error(self, row: np.ndarray) -> float:
        return self.sd * float(np.linalg.norm(self.r_inv.T @ row))

    def estimate(self, row: np.ndarray) -> tuple[float, float]:
        """Return the estimate and its standard error on the analysis scale."""
        value = self.centered_estimate(row) + float(row[0]) * self.origin
        return value, self.standard_error(row)

    def recording_error(self, row: np.ndarray) -> float:
        """Bound the error in a contrast from storing recorded decimals in binary64."""
        weights = np.abs(self.x @ (self.r_inv @ (self.r_inv.T @ row)))
        spacing = np.spacing(1.0 if self.log_scale else np.abs(self.y + self.origin))
        return float(np.sum(weights * spacing))

    def comparison_guard(self, row: np.ndarray) -> float:
        """Select contrasts that need exact evaluation before a comparison."""
        size = float(np.abs(self.y).max()) * float(
            np.abs(row) @ np.hypot.reduce(self.r_inv, axis=1)
        )
        return 2.0**-20 * size + 4 * self.recording_error(row)

    def prediction_leverage(self, row: np.ndarray) -> float:
        """Return the leverage of a prediction row."""
        weights = row @ self.r_inv
        # BLAS dot products can overflow without triggering NumPy's error handling.
        return float(np.sum(np.square(weights)))

    def interval(self, row: np.ndarray) -> tuple[float, float, float]:
        """Return the point estimate and pointwise interval on the reported scale."""
        return self.report_interval(row, self.critical * self.standard_error(row))

    def report_interval(self, row: np.ndarray, width: float) -> tuple[float, float, float]:
        """Add the response origin only after computing both endpoints."""
        value = self.centered_estimate(row)
        origin = float(row[0]) * self.origin
        return (
            self.back(origin + value),
            self.back(origin + (value - width)),
            self.back(origin + (value + width)),
        )

    def standardized(self, index: int) -> float | None:
        """Return the internally standardized residual when it is defined."""
        # A unit alone in a cell a term needs has leverage one and a zero residual by
        # construction; dividing rounding error by rounding error would flag it.
        spare = 1.0 - float(self.leverage[index])
        if self.sd == 0 or spare <= LEVERAGE_ONE:
            return None
        return float(self.residuals[index]) / (self.sd * math.sqrt(spare))

    def deleted_error(self, index: int) -> tuple[float, float]:
        """Refit without one unit and return residual SS and residual standard deviation."""
        x = np.delete(self.x, index, axis=0)
        if self.means is None:
            y = np.delete(self.y, index)
            response = response_rounding(x, y, None if self.log_scale else self.origin)
        else:
            # The removed reading can set the origin. Start from the retained readings,
            # because rounding a reported unit mean can erase part of a step.
            groups = [list(group) for i, group in enumerate(self.means.groups) if i != index]
            means = UnitMeans(groups, log_scale=self.log_scale)
            retained = None
            if (reps := self._response_rounding.replicates) is not None:
                cells = reps.cells[:index] + reps.cells[index + 1 :]
                retained = Replicates(means, cells, reps.offset)
            y = means.centered
            response = response_rounding(x, y, means.origin, means, retained)
        _, _, residuals, _ = refine(x, y, PrefixQR(x), response)
        return _squares(residuals, self.df - 1)

    def deleted_residual_sum_of_squares(self, index: int) -> float:
        """Return the residual sum of squares after deleting one observation."""
        return self.deleted_error(index)[0]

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

    @cached_property
    def boundary(self) -> BoundaryTest:
        """Share exact normal equations across the decisions that need them."""
        return BoundaryTest(self.x, self.y, self._response_rounding.means, self.df)

    def nested_test(
        self, reduced: list[int], added: list[int], error: "EffectsOLS | None" = None
    ) -> tuple[float, float, float]:
        """Return a term's sum of squares, F statistic, and p-value."""
        qr = PrefixQR(self.x[:, reduced + added], full_rounding=self._rounding)
        basis = qr.q[:, : len(reduced)]
        added_basis = qr.q[:, len(reduced) :]
        *parts, residuals, _ = refine(self.x[:, reduced], self.y, qr, self._response_rounding)
        error = self if error is None else error
        floor = self._response_rounding.floor if error.rss == 0 else 0.0

        near_floor = False

        def projected_ss(values: np.ndarray) -> tuple[float, float, float]:
            nonlocal near_floor
            projection = added_basis.T @ values
            length = vector_norm(projection)
            if floor and math.isclose(length, floor, rel_tol=RECHECK):
                near_floor = True
            if length <= max(floor, ROUNDING * vector_norm(values)):
                return 0.0, 0.0, length
            return *_squares(projection, len(added)), length

        sum_of_squares, root_mean, length = projected_ss(residuals)
        # A real interaction can remain in the reduced residual even when the
        # marginal term being tested is zero on the recorded decimal scale.
        change = self._response_rounding.conversion
        if error.rss == 0 and sum_of_squares and change is not None:
            adjusted = residuals + (change - basis @ (basis.T @ change))
            if not projected_ss(adjusted)[0]:
                sum_of_squares = 0.0
        radius = ROUNDING * vector_norm(residuals)
        if near_floor and radius <= floor:
            floor_sum = self.boundary.at_floor(reduced, added, floor)
            if floor_sum is not None:
                sum_of_squares = float(floor_sum)
                if floor_sum and sum_of_squares / len(added) == 0:
                    raise UnrepresentableSum
        mean_error = error.rss / error.df

        def f_test(total: float, root_mean: float) -> tuple[float, float, float]:
            if error.sd and min(mean_error, total / len(added)) < 2.0**-1022:
                ratio = root_mean / error.sd
                statistic = ratio * ratio
            elif error.sd:
                statistic = total / len(added) / mean_error
            else:
                statistic = math.inf if total > 0 else 0.0
            return total, statistic, float(stats.f.sf(statistic, len(added), error.df))

        result = f_test(sum_of_squares, root_mean)
        if error.sd and error is self:
            # Beside a large omitted interaction an absolute projection error
            # can cross the cutoff even when the computed tail is far from it.
            near = math.isclose(result[2], self.test_level, rel_tol=RECHECK)
            if not near and radius > RECHECK * error.sd:
                critical = (
                    error.critical
                    if len(added) == 1
                    else math.sqrt(len(added) * stats.f.isf(self.test_level, len(added), error.df))
                )
                near = min(length, abs(length - critical * error.sd)) <= radius
            if near:
                checked = self.boundary.term(reduced, added, self.test_level, error.rss)
                if checked is not None:
                    return checked
                projection = refine_projection(
                    self.boundary, qr, reduced + added, parts, self._response_rounding
                )
                if vector_norm(projection) <= ROUNDING * math.sqrt(error.df) * error.sd:
                    return f_test(0.0, 0.0)
                return f_test(*_squares(projection, len(added)))
        return result
