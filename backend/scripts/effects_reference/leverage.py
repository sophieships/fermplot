"""Support in the fitted factor ranges under the run leverage bound."""

import numpy as np

from .designs import monomial_columns

TOLERANCE = 1e-9


class Region:
    """Tested settings and largest run leverage for one response fit."""

    def __init__(self, design, covariance_factor):
        self.design = design
        self.covariance_factor = covariance_factor
        self.points = np.unique(design.coded[:, : design.factor_width], axis=0)
        self.categories = self.points[:, design.categorical]
        numeric = self.points[:, design.numeric]
        self.lower, self.upper = numeric.min(axis=0), numeric.max(axis=0)
        rows = monomial_columns(design.coded, design.terms.values())
        self.max_leverage = self._leverage(rows).max()

    def _leverage(self, rows):
        return ((rows @ self.covariance_factor) * rows).sum(axis=-1)

    def leverage(self, points, *, block=None):
        """Return leverage for the prediction row at each setting."""
        return self._leverage(self.design.prediction_rows(points, block=block))

    def contains(self, numeric, leverage):
        """Check numeric ranges and leverage for a fitted categorical combination."""
        numeric = np.atleast_2d(numeric)
        in_range = ((self.lower <= numeric) & (numeric <= self.upper)).all(axis=1)
        return in_range & (leverage <= self.max_leverage * (1 + TOLERANCE))

    def boundary(self, numeric, leverage):
        """Report whether the setting is on a numeric limit or the leverage bound."""
        return bool(
            (numeric == self.lower).any()
            or (numeric == self.upper).any()
            or abs(leverage - self.max_leverage) <= self.max_leverage * TOLERANCE
        )

    def support(self, point, *, block=None):
        """Name the reason a setting is outside, or whether it was tested."""
        numeric = point[self.design.numeric]
        matches = (self.categories == point[self.design.categorical]).all(axis=1)
        outside = (numeric < self.lower) | (numeric > self.upper)
        h = self.leverage(point, block=block)[0]
        result = {"leverage": h, "max_leverage": self.max_leverage}
        has_combination = matches.any()
        if outside.any() or not has_combination:
            categories = np.asarray(self.design.factor_categories)
            excluded = categories & (not has_combination)
            excluded[~categories] = outside
            factors = np.asarray(self.design.factors)[excluded].tolist()
            return result | {"status": "outside_range", "factors": factors}
        if not self.contains(numeric, h)[0]:
            return result | {"status": "hidden_extrapolation"}
        observed = (self.design.coded[:, : self.design.factor_width] == point).all(axis=1)
        if block is not None:
            observed &= np.asarray(self.design.blocks) == block
        if observed.any():
            return result | {"status": "tested"}
        return result | {
            "status": "untested",
            "message": "Within tested ranges. Combination untested.",
        }
