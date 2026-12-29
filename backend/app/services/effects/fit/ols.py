"""Plain IEEE 754 binary64 QR least-squares inference for Effects."""

import math
from collections.abc import Mapping

import numpy as np
from scipy import linalg, stats

from app.services.design_conditioning import column_normalized_svd, column_scales
from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.measurements import reported_exp, response_origin
from app.services.effects.fit.tolerances import (
    CONDITION_REFUSAL_LIMIT,
    LEVERAGE_ONE,
    PROJECTION_ZERO_TOLERANCE,
    ZERO_VARIANCE_RATIO,
)


def unsupported_term(matrix: np.ndarray, ends: list[int]) -> int | None:
    """Return the first term whose column prefix lacks numerical rank or residual df."""
    for index, end in enumerate(ends):
        if matrix.shape[0] <= end:
            return index
        prefix = matrix[:, :end]
        if np.any(np.hypot.reduce(prefix, axis=0) == 0):
            return index
        svd = column_normalized_svd(prefix)
        if svd.rank < end:
            return index
    return None


class EffectsOLS:
    """A binary64 QR fit with intervals, nested term tests, and residual diagnostics."""

    def __init__(
        self,
        x: np.ndarray,
        y: np.ndarray,
        *,
        log_scale: bool,
        test_level: float,
        origin: float | None = None,
        spread: float | None = None,
        residual_df: int | None = None,
    ) -> None:
        """Fit analysis values, or differences already taken from a supplied origin."""
        self.x = np.asarray(x, dtype=float)
        values = np.asarray(y, dtype=float)
        has_intercept = bool(np.all(self.x[:, 0] == 1))
        if origin is None:
            origin = response_origin(values) if has_intercept else 0.0
            values = values - origin
        self.origin = origin
        self.y = values
        self.spread = float(np.ptp(self.y)) if spread is None else spread

        scales = column_scales(self.x)
        q, r_scaled = np.linalg.qr(self.x / scales, mode="reduced")
        effects = q.T @ self.y
        residuals = self.y - q @ effects
        self._beta_centered = linalg.solve_triangular(r_scaled, effects, lower=False) / scales
        self.beta = self._beta_centered.copy()
        if has_intercept:
            self.beta[0] += origin
        self.r_inv = (
            linalg.solve_triangular(r_scaled, np.eye(self.x.shape[1]), lower=False)
            / scales[:, None]
        )
        self.leverage = np.sum(q * q, axis=1)
        self.df = self.x.shape[0] - self.x.shape[1] if residual_df is None else residual_df
        self.floor = (
            PROJECTION_ZERO_TOLERANCE
            * float(np.linalg.norm(self.y - self.y.mean()))
            / math.sqrt(len(self.y))
        )

        res_norm = float(np.linalg.norm(residuals))
        raw_sd = res_norm / math.sqrt(self.df)
        if raw_sd <= ZERO_VARIANCE_RATIO * self.spread:
            self.zero_variance = True
            self.sd = 0.0
            self.rss = 0.0
            self.residuals = np.zeros_like(residuals)
        else:
            self.zero_variance = False
            self.sd = raw_sd
            self.rss = res_norm * res_norm
            self.residuals = residuals
            if not (math.isfinite(self.sd) and math.isfinite(self.rss)) or self.rss == 0.0:
                raise OverflowError("Residual sum of squares exceeds the reporting range")

        self.test_level = test_level
        self.critical = float(stats.t.isf(test_level / 2, self.df))
        self.log_scale = log_scale
        self.back = reported_exp if log_scale else float

    @property
    def centered_beta(self) -> np.ndarray:
        """Return the centered regression coefficients as a read-only vector."""
        view = self._beta_centered.view()
        view.setflags(write=False)
        return view

    def well_conditioned(self) -> bool:
        """Return whether the design matrix and inverse R pass the conditioning gate."""
        if self.x.ndim != 2 or not self.x.size or not np.isfinite(self.x).all():
            return False
        p = self.x.shape[1]
        if self.r_inv.shape != (p, p) or not np.isfinite(self.r_inv).all():
            return False
        svd = column_normalized_svd(self.x)
        if svd.rank != p or svd.ill_conditioned(CONDITION_REFUSAL_LIMIT):
            return False
        q = self.x @ self.r_inv
        return bool(np.allclose(q.T @ q, np.eye(p), rtol=0, atol=1e-8))

    def sum_of_squares(self, values: np.ndarray, source: np.ndarray) -> float:
        """Suppress projection noise relative to the vector being projected."""
        norm = float(np.linalg.norm(values))
        if norm <= PROJECTION_ZERO_TOLERANCE * float(np.linalg.norm(source)):
            return 0.0
        total = norm * norm
        if not math.isfinite(total) or total == 0.0:
            raise OverflowError("Projected sum of squares exceeds the reporting range")
        return total

    def centered_estimate(self, row: np.ndarray) -> float:
        """Evaluate a row before restoring the response origin."""
        value = float(row @ self._beta_centered)
        if (
            self.zero_variance
            and row[0] == 0
            and abs(value) <= PROJECTION_ZERO_TOLERANCE * self.spread * float(np.linalg.norm(row))
        ):
            return 0.0
        return value

    def standard_error(self, row: np.ndarray) -> float:
        """Return the standard error of a linear combination on the analysis scale."""
        return self.sd * float(np.linalg.norm(self.r_inv.T @ row))

    def estimate(self, row: np.ndarray) -> tuple[float, float]:
        """Return the estimate and its standard error on the analysis scale."""
        return self.centered_estimate(row) + float(row[0]) * self.origin, self.standard_error(row)

    def prediction_leverage(self, row: np.ndarray) -> float:
        """Return the leverage of a prediction row."""
        return float(np.sum(np.square(row @ self.r_inv)))

    def report_interval(
        self, row: np.ndarray, width: float | None
    ) -> tuple[float, float | None, float | None]:
        """Return a point estimate and its interval (or None if withheld) on the reported scale."""
        origin = float(row[0]) * self.origin
        value = self.centered_estimate(row)
        estimate = self.back(origin + value)
        if width is None:
            return estimate, None, None
        return estimate, self.back(origin + (value - width)), self.back(origin + (value + width))

    def marginal_interval(
        self, design: EffectsDesign, fixed: Mapping[int, Level]
    ) -> tuple[float, float | None, float | None]:
        """Return a reported mean and its interval, averaging unfixed variables."""
        row = design.row(fixed)
        return self.report_interval(
            row, None if self.zero_variance else self.critical * self.standard_error(row)
        )

    def standardized(self, index: int) -> float | None:
        """Return the internally standardized residual when it is defined."""
        spare = 1.0 - float(self.leverage[index])
        if self.zero_variance or spare <= LEVERAGE_ONE:
            return None
        return float(self.residuals[index]) / (self.sd * math.sqrt(spare))

    def deleted_error(self, index: int) -> float:
        """Refit without one unit and return the deleted residual SD (0.0 below floor)."""
        return EffectsOLS(
            np.delete(self.x, index, axis=0),
            np.delete(self.y, index),
            log_scale=self.log_scale,
            test_level=self.test_level,
        ).sd

    def nested_test(
        self, reduced: list[int], added: list[int], error: "EffectsOLS | None" = None
    ) -> tuple[float, float | None, float | None]:
        """Return a term's SS, F statistic, and p-value (None when error variance is zero)."""
        error = self if error is None else error
        sub = self.x[:, reduced + added]
        q, _ = np.linalg.qr(sub / column_scales(sub), mode="reduced")
        ss = self.sum_of_squares(q[:, len(reduced) :].T @ self.y, self.y)
        if error.zero_variance:
            return ss, None, None
        statistic = (ss / len(added)) / (error.rss / error.df)
        if not math.isfinite(statistic):
            raise OverflowError("Term F statistic exceeds the reporting range")
        return ss, statistic, float(stats.f.sf(statistic, len(added), error.df))
