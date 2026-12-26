"""The numeric coordinate shared by the Effects fit, its predictions and the design planner."""

import math
from decimal import Decimal
from fractions import Fraction

# Exact conversion expands the exponent into digits, so a short request such as 1E+999999999
# must be decided first. Storable levels stay far inside this range.
_EXPONENT_LIMIT = 5000


def coded_coordinate(
    value: Decimal, center: Decimal | Fraction, half_range: Decimal | Fraction
) -> float:
    """Return ``(value - center) / half_range`` rounded once to binary64, ties to even.

    The result does not depend on the ambient decimal context. A coordinate too large for
    binary64 returns a signed infinity.
    """
    if value and value.adjusted() > _EXPONENT_LIMIT:
        return math.copysign(math.inf, value)
    if value and value.adjusted() < -_EXPONENT_LIMIT:
        value = Decimal((value.is_signed(), (1,), -_EXPONENT_LIMIT))
    exact = (Fraction(value) - Fraction(center)) / Fraction(half_range)
    try:
        return float(exact)
    except OverflowError:
        return math.inf if exact > 0 else -math.inf
