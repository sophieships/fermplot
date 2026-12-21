"""Independent check of the unscaled prediction covariance used by Effects."""

from fractions import Fraction

import numpy as np

from app.services.effects.fit.ols import EffectsOLS, unsupported_term

__all__ = ["prediction_covariance_error_bound"]

_MAX_RELATIVE_ERROR = Fraction(1, 10**8)


def _integer_rows(matrix: np.ndarray) -> tuple[np.ndarray, int]:
    """Express finite binary64 entries exactly with a common power-of-two denominator."""
    ratios = [value.as_integer_ratio() for value in matrix.ravel().tolist()]
    scale = max(d for _, d in ratios)
    integers = np.array([n * (scale // d) for n, d in ratios], dtype=object)
    return integers.reshape(matrix.shape), scale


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

    design, dx = _integer_rows(x)
    if p * max(abs(design).flat).bit_length() > 4096:
        return None
    factor, db = _integer_rows(r_inv)
    scale = (dx * db) ** 2
    # For A = (XᵀX)¹ᐟ² U, AᵀA and AAᵀ have the same eigenvalues. The row
    # sum bound on AᵀA − I therefore controls the full covariance UUᵀ.
    error = factor.T @ (design.T @ design) @ factor - scale * np.eye(p, dtype=object)
    bound = Fraction(max(abs(error).sum(axis=1)), scale)
    return bound if bound <= _MAX_RELATIVE_ERROR else None
