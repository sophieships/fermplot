"""Report sums and mean squares without dividing a rounded subnormal."""

import math
from fractions import Fraction

import numpy as np

from app.services.effects.fit.refined_tests import RefinedTest
from app.services.effects.fit.refinement import ResponseRounding, UnrepresentableSum


def projection_squares(values: np.ndarray, df: int = 1) -> tuple[float, float]:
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


def residual_squares(
    x: np.ndarray,
    y: np.ndarray,
    response: ResponseRounding,
    residuals: np.ndarray,
    df: int,
) -> tuple[float | Fraction, float]:
    """Keep a subnormal residual sum unrounded through the checks against pure error."""
    if not 0 < np.max(np.abs(residuals)) < math.sqrt(df) * 2.0**-511:
        return projection_squares(residuals, df)
    # At half the smallest step, even a correctly rounded residual norm can change
    # whether the mean square vanishes. Check the original observations instead.
    size = math.hypot(*residuals.tolist())
    engine = RefinedTest(x, y, response.means, df, max(size * size, math.ulp(0.0)))
    if engine.residual is None:
        raise UnrepresentableSum
    total = engine.residual[0] / engine.scale**2
    if total and not float(total / df):
        raise UnrepresentableSum
    return total, math.sqrt(float(total * 2**1022 / df)) * 2.0**-511
