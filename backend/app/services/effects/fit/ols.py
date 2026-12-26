"""Least-squares inference for Effects on the selected model's columns."""

import math
from dataclasses import dataclass
from decimal import Decimal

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


def response_origin(values: np.ndarray) -> float:
    """Choose the point in the response range closest to zero.

    Subtracting a large reading from much smaller ones can erase their differences.
    """
    return max(float(values.min()), min(0.0, float(values.max())))


def _projection_rounding(r: np.ndarray) -> float:
    """Estimate relative projection accuracy independently of column units."""
    scaled = r / np.hypot.reduce(r, axis=0)
    return max(ROUNDING, float(np.finfo(float).eps * np.linalg.cond(scaled)))


@dataclass(frozen=True, slots=True)
class _ResponseRounding:
    floor: float
    conversion: np.ndarray | None


def _response_rounding(y: np.ndarray, origin: float) -> _ResponseRounding:
    """Keep the centered tolerance separate from rounding of recorded decimals."""
    centered = float(np.linalg.norm(y - y.mean()))
    spacing = float(np.diff(np.unique(y)).min(initial=math.inf))
    floor = min(float(np.finfo(float).eps) * centered, spacing / 4)
    if not origin or centered == 0:
        return _ResponseRounding(floor, None)
    # A grouped mean can contain a fractional step lost on restoring the origin.
    readings = y + origin
    if not np.array_equal(readings - origin, y):
        return _ResponseRounding(floor, None)
    change = np.array([float(Decimal(str(v)) - Decimal.from_float(v)) for v in readings.tolist()])
    if not 0 < np.linalg.norm(change) <= spacing / 4:
        return _ResponseRounding(floor, None)
    return _ResponseRounding(floor, change)


def _refine(
    x: np.ndarray,
    y: np.ndarray,
    q: np.ndarray,
    r: np.ndarray,
    rounding: float,
    response: _ResponseRounding,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Refine the QR solution and residual using extended-precision dot products."""
    beta = solve_triangular(r, q.T @ y)
    # Subtracting two rounded predictions loses small departures from a large fitted effect.
    weights = [1.0, *(-beta).tolist()]
    defect = np.array(
        [
            math.sumprod(weights, [float(value), *row.tolist()])
            for value, row in zip(y, x, strict=True)
        ]
    )
    projected = q.T @ defect
    correction = solve_triangular(r, projected)
    residuals = defect - q @ projected
    defect_norm = float(np.linalg.norm(defect))
    tolerance = max(response.floor, rounding * defect_norm)
    change = response.conversion
    if np.linalg.norm(residuals) <= tolerance or (
        change is not None
        and np.linalg.norm(residuals + (change - q @ (q.T @ change))) <= tolerance
    ):
        residuals.fill(0.0)
    return beta, correction, residuals, defect_norm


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
    ) -> None:
        """Fit analysis values, or differences already taken from a supplied origin."""
        self.x = x
        if origin is None:
            origin = response_origin(y) if np.all(x[:, 0] == 1) else 0.0
            y = y - origin
        self.origin, self.y = origin, y
        q, r = np.linalg.qr(x)
        self._rounding = _projection_rounding(r)
        self._response_rounding = _response_rounding(y, 0.0 if log_scale else origin)
        self._base, self._correction, self.residuals, defect_norm = _refine(
            x, y, q, r, self._rounding, self._response_rounding
        )
        self.beta = self._base + self._correction
        self.beta[0] += origin
        self.r_inv = solve_triangular(r, np.eye(r.shape[0]))
        # The norm of each row of R⁻¹ converts a residual tolerance into coefficient units.
        # Split-plot variance weights change by stratum, but this correction does not.
        sensitivity = np.linalg.norm(self.r_inv, axis=1)
        self._precision = ROUNDING * defect_norm * sensitivity
        # An exact fit can resolve a numerical zero as an effect. Keep this guard
        # off prediction rows: a small coordinate can produce a genuine tiny mean.
        self._contrast_precision = (
            max(self._response_rounding.floor, self._rounding * defect_norm) * sensitivity
            if not self.residuals.any()
            else self._precision
        )
        change = self._response_rounding.conversion
        self._contrast_change = (
            solve_triangular(r, q.T @ change)
            if change is not None and not self.residuals.any()
            else None
        )
        self.floor = ROUNDING * float(np.std(y))
        self.leverage = np.sum(q * q, axis=1)
        self.df = x.shape[0] - x.shape[1]
        self.rss = float(self.residuals @ self.residuals)
        self.sd = math.sqrt(self.rss / self.df)
        self.test_level = test_level
        self.critical = float(stats.t.isf(test_level / 2, self.df))
        self.log_scale = log_scale
        self.back = math.exp if log_scale else float

    def sum_of_squares(self, values: np.ndarray, source: np.ndarray) -> float:
        """Suppress projection noise relative to the vector being projected."""
        total = float(values @ values)
        return total if total > self._rounding**2 * float(source @ source) else 0.0

    def centered_estimate(self, row: np.ndarray) -> float:
        """Evaluate a row before restoring the response origin."""
        # Apply the correction to this contrast before rounding back to one number.
        # Adding it to each coefficient first can erase a small difference between levels.
        weights = row.tolist()
        value = math.sumprod(weights, self._base.tolist())
        correction = math.sumprod(weights, self._correction.tolist())
        precision = self._contrast_precision if row[0] == 0 else self._precision
        estimate = value + correction
        threshold = abs(row) @ precision
        if abs(estimate) <= threshold:
            return 0.0
        if row[0] == 0 and self._contrast_change is not None:
            if abs(estimate + row @ self._contrast_change) <= threshold:
                return 0.0
        return estimate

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

    def deleted_residual_sum_of_squares(self, index: int) -> float:
        """Refit without one unit and return the residual sum of squares."""
        kept = np.arange(len(self.y)) != index
        x, responses = self.x[kept], self.y[kept]
        q, r = np.linalg.qr(x)
        _, _, residuals, _ = _refine(
            x,
            responses,
            q,
            r,
            _projection_rounding(r),
            _response_rounding(responses, 0.0 if self.log_scale else self.origin),
        )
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
        x = self.x[:, reduced]
        basis, r = np.linalg.qr(x)
        _, _, residuals, _ = _refine(x, self.y, basis, r, self._rounding, self._response_rounding)
        q, _ = np.linalg.qr(self.x[:, augmented])
        sum_of_squares = self.sum_of_squares(q.T @ residuals, residuals)
        error = self if error is None else error
        # A real interaction can remain in the reduced residual even when the
        # marginal term being tested is zero on the recorded decimal scale.
        change = self._response_rounding.conversion
        if error.rss == 0 and sum_of_squares and change is not None:
            adjusted = residuals + (change - basis @ (basis.T @ change))
            if not self.sum_of_squares(q.T @ adjusted, adjusted):
                sum_of_squares = 0.0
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
