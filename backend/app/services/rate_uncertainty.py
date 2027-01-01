"""Slope evidence and the conditions under which its uncertainty can be reported."""

import math
from array import array
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal


@dataclass(frozen=True, slots=True)
class RateFitEvidence:
    """Fit cardinality, determination, slope uncertainty and actual included native-hour bounds.

    ``standard_error`` covers only the scatter of the observations about the fit and is
    withheld, with ``standard_error_reason``, when the residuals are serially correlated or fewer
    than three distinct times contribute.
    """

    n: int = 0
    r_squared: float | None = None
    r_squared_reason: Literal["constant_response", "fit_unavailable"] | None = "fit_unavailable"
    actual_start_hours: float | None = None
    actual_end_hours: float | None = None
    standard_error: float | None = None
    degrees_of_freedom: int | None = None
    residual_autocorrelation: float | None = None
    standard_error_reason: (
        Literal["autocorrelated_residuals", "insufficient_distinct_times", "fit_unavailable"] | None
    ) = "fit_unavailable"


def rational_sqrt(value: Fraction) -> float:
    shift = max(0, 129 - (value.numerator.bit_length() - value.denominator.bit_length()) // 2)
    root = math.isqrt((value.numerator << 2 * shift) // value.denominator)
    return float(Fraction(root, 1 << shift))


def uncertainty_reason(
    times: array[float], start: float | None, end: float | None, autocorrelation: Fraction | None
) -> Literal["insufficient_distinct_times", "autocorrelated_residuals"] | None:
    if not any(t != start and t != end for t in times):
        return "insufficient_distinct_times"
    if autocorrelation is not None and autocorrelation > 0 and len(times) * autocorrelation**2 > 4:
        return "autocorrelated_residuals"
    return None
