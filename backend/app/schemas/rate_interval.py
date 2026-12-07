"""The 95% interval of a retained rate slope, derived when a result is read.

The Student t quantile comes from a numeric library, so it is never retained: stored
evidence stays bit-identical on replay whatever the library's last digit is
(docs/contracts/scientific-specifications.md).
"""

import math

from scipy.special import stdtrit

from app.schemas.common import ClosedStrict
from app.schemas.retained_balance_results import RetainedResponseResult
from app.schemas.retained_inputs import RetainedRateFit


class RateInterval(ClosedStrict):
    """Bounds of ``slope ± t(0.975, n - 2) × standard error``, null when withheld.

    The interval covers the scatter of the observations about the fit. It does not
    cover calibration, model form or the choice of window.
    """

    interval_low: float | None
    interval_high: float | None


def rate_interval(scalar: RetainedResponseResult) -> RateInterval | None:
    """Return the interval of a rate result, or None where no uncertainty was retained."""
    fit = scalar.fit
    if not isinstance(fit, RetainedRateFit):
        return None
    return slope_interval(scalar.value, fit.standard_error, fit.degrees_of_freedom)


def slope_interval(
    slope: float | None, standard_error: float | None, degrees_of_freedom: int | None
) -> RateInterval:
    """Return ``slope ± t(0.975, degrees_of_freedom) × standard_error``, null when withheld."""
    if slope is None or standard_error is None or degrees_of_freedom is None:
        return RateInterval(interval_low=None, interval_high=None)
    half_width = float(stdtrit(degrees_of_freedom, 0.975)) * standard_error
    low, high = slope - half_width, slope + half_width
    if not (math.isfinite(low) and math.isfinite(high)):
        return RateInterval(interval_low=None, interval_high=None)
    return RateInterval(interval_low=low, interval_high=high)
