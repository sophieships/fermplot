"""Independent check of the unscaled prediction covariance used by Effects."""

from fractions import Fraction

import numpy as np

from app.services.effects.fit.ols import EffectsOLS, unsupported_term
from app.services.effects.fit.term_precision import BoundaryTest
from app.services.exact_design import integer_rows

__all__ = ["QuadraticSupport", "prediction_covariance_error_bound", "supports_binary64_search"]

_MAX_RELATIVE_ERROR = Fraction(1, 10**8)


def prediction_covariance_error_bound(fit: EffectsOLS) -> Fraction | None:
    """Bound relative leverage error for every nonzero row before query rounding.

    Checks only the stored inverse QR factor against the fixed independent-unit
    design. The caller owns coding, fit identity, response and residual variance.
    Zero means exact agreement. Test with ``is not None`` because unsupported
    or inconclusive checks return None and must withhold a decision.
    """
    if type(fit) is not EffectsOLS:
        return None
    x, r_inv = fit.x, fit.r_inv
    if x.ndim != 2 or not x.size or x.size > 200_000:
        return None
    p = x.shape[1]
    if p > 32 or r_inv.shape != (p, p):
        return None
    if any(m.dtype != np.float64 or not np.isfinite(m).all() for m in (x, r_inv)):
        return None
    try:
        with np.errstate(all="raise"):
            if unsupported_term(x, [p]) is not None:
                return None
    except (FloatingPointError, np.linalg.LinAlgError):
        return None

    design, dx = integer_rows(x)
    if p * max(abs(design).flat).bit_length() > 4096:
        return None
    factor, db = integer_rows(r_inv)
    scale = (dx * db) ** 2
    # For A = (XᵀX)¹ᐟ² U, AᵀA and AAᵀ have the same eigenvalues. The row
    # sum bound on AᵀA − I therefore controls the full covariance UUᵀ.
    error = factor.T @ (design.T @ design) @ factor - scale * np.eye(p, dtype=object)
    bound = Fraction(max(abs(error).sum(axis=1)), scale)
    return bound if bound <= _MAX_RELATIVE_ERROR else None


class QuadraticSupport:
    """Compare encoded rows with the attained training maximum in integer arithmetic."""

    def __init__(self, system: BoundaryTest) -> None:
        inverse, self.determinant = system.inverse
        self.inverse = inverse * system.widths * system.widths[:, None]
        maximum = max(((system.rows @ inverse) * system.rows).sum(axis=1))
        self.maximum = Fraction(maximum, self.determinant)
        self.limit = self.maximum * Fraction(1_000_000_001, 1_000_000_000)

    def leverage(self, row: np.ndarray) -> Fraction:
        values, scale = integer_rows(row)
        return Fraction(int(values @ self.inverse @ values), self.determinant * scale**2)


def supports_binary64_search(fit: EffectsOLS) -> bool:
    """Reserve less than a tenth of the support tolerance for QR and query rounding."""
    error = prediction_covariance_error_bound(fit)
    if error is None:
        return False
    # For the minimum-norm weights w with row = w X, ||w||² = h.
    # Thus || |row| |U| || <= sqrt(h) || |X| |U| ||_F even for unequal column scales.
    amplification = np.linalg.norm(abs(fit.x) @ abs(fit.r_inv))
    rounding = 8 * (fit.x.shape[1] + 4) * np.finfo(float).eps * max(1.0, amplification)
    return bool(float(error) + rounding <= 1e-10)
