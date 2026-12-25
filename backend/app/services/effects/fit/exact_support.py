"""Exact leverage comparisons with the largest leverage of the fitted rows."""

import math

import numpy as np

from app.services.exact_design import adjugate, integer_rows

_PARTS = 10**9  # The support tolerance is one part in this many.


class ExactSupport:
    """Compare h(x) = x (XᵀX)⁻¹ xᵀ with its maximum over the fitted rows.

    Rounding in the inverse QR factor, in Q and in the query can each exceed the
    tolerance. Comparisons are exact from the binary64 model rows, after coding.
    """

    def __init__(self, x: np.ndarray) -> None:
        """Factor XᵀX once. The fit has already refused a rank-deficient matrix."""
        distinct, counts = np.unique(x, axis=0, return_counts=True)
        rows, self._scale = integer_rows(distinct)
        inverse = adjugate(rows.T @ (counts.astype(object)[:, None] * rows))
        if inverse is None:
            raise ValueError("Support requires linearly independent model columns")
        # A common factor, like the determinant, cancels from every comparison.
        self._weights = inverse[0] // math.gcd(*inverse[0].flat)
        self._maximum = max(((rows @ self._weights) * rows).sum(axis=1))

    def _ratio(self, row: np.ndarray) -> tuple[int, int]:
        """Return integers proportional to h(row) and the fitted maximum."""
        integers, scale = integer_rows(row)
        leverage = int(integers @ self._weights @ integers)
        return leverage * self._scale**2, self._maximum * scale**2

    def contains(self, row: np.ndarray) -> bool:
        """Return whether h(row) ≤ h_max (1 + 10⁻⁹)."""
        leverage, maximum = self._ratio(row)
        return leverage * _PARTS <= maximum * (_PARTS + 1)

    def reaches_boundary(self, row: np.ndarray) -> bool:
        """Return whether h(row) ≥ h_max (1 − 10⁻⁹)."""
        leverage, maximum = self._ratio(row)
        return leverage * _PARTS >= maximum * (_PARTS - 1)

    def covers(self, bounds: np.ndarray) -> bool:
        """Sufficient bound on every real row in the closed coordinate intervals.

        Write a row as (center + displacement) / (2 * scale). Keep the
        linear term signed until after the matrix multiplication. Bound
        each second-order term by its magnitude.
        """
        ends, scale = integer_rows(bounds)
        center = ends[:, 1] + ends[:, 0]
        radius = ends[:, 1] - ends[:, 0]
        projected = self._weights @ center
        upper = center @ projected + 2 * (radius @ abs(projected))
        upper += radius @ abs(self._weights) @ radius
        return upper * self._scale**2 * _PARTS <= self._maximum * (2 * scale) ** 2 * (_PARTS + 1)
