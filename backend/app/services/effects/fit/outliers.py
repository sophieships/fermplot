"""Test for an outlying unit in a fitted study response."""

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum

from scipy import stats


class OutlierUnavailableReason(StrEnum):
    """Why a fitted response cannot be tested for an outlying unit."""

    INSUFFICIENT_RESIDUAL_DF = "insufficient_residual_df"
    ZERO_RESIDUAL_SUM_OF_SQUARES = "zero_residual_sum_of_squares"
    EXACT_FIT_WITHOUT_ONE_UNIT = "exact_fit_without_one_unit"
    SPLIT_PLOT = "split_plot"
    NO_DEFINED_RESIDUALS = "no_defined_residuals"


@dataclass(frozen=True, slots=True)
class OutlierTest:
    """The test of the unit with the largest absolute externally studentized residual."""

    unit_id: str
    studentized_residual: float
    df: int
    p_value: float
    adjusted_p_value: float
    significance_level: float
    flagged: bool


def study_outlier_test(
    residuals: Iterable[tuple[str, float | None]],
    *,
    residual_df: int,
    residual_sum_of_squares: float,
    significance_level: float,
    refit_rss_without: Callable[[int], float],
) -> OutlierTest | OutlierUnavailableReason:
    """Return the outlier test or the reason it is unavailable."""
    if residual_df < 2:
        return OutlierUnavailableReason.INSUFFICIENT_RESIDUAL_DF
    if residual_sum_of_squares == 0:
        return OutlierUnavailableReason.ZERO_RESIDUAL_SUM_OF_SQUARES
    df = residual_df - 1
    mean_square = residual_sum_of_squares / residual_df
    scale = math.sqrt(df * mean_square)
    refit_threshold = residual_sum_of_squares / 2
    candidates = []
    for index, (unit_id, residual) in enumerate(residuals):
        if residual is None:
            continue
        deleted_rss = mean_square * (residual_df - residual**2)
        # Subtracting similar sums of squares can erase the noise in the refitted model.
        if deleted_rss <= refit_threshold:
            deleted_rss = refit_rss_without(index)
        if deleted_rss == 0:
            return OutlierUnavailableReason.EXACT_FIT_WITHOUT_ONE_UNIT
        studentized = residual * (scale / math.sqrt(deleted_rss))
        if not math.isfinite(studentized):
            raise OverflowError("studentized residual exceeds the reported scale")
        candidates.append((unit_id, studentized))
    if not candidates:
        return OutlierUnavailableReason.NO_DEFINED_RESIDUALS
    unit_id, studentized = max(candidates, key=lambda candidate: abs(candidate[1]))
    t = abs(studentized)
    # SciPy squares t. Only the one- and two-degree tails can remain
    # representable when that square overflows.
    if df == 1:
        p_value = 2 * math.atan2(1, t) / math.pi
    elif df == 2:
        # Direct subtraction in 1 − t/h loses the entire tail for large t.
        h = math.hypot(t, math.sqrt(2))
        p_value = (1 / h) / (h / 2 + t / 2)
    else:
        p_value = 2 * float(stats.t.sf(t, df))
    adjusted_p = min(1.0, len(candidates) * p_value)
    return OutlierTest(
        unit_id=unit_id,
        studentized_residual=studentized,
        df=df,
        p_value=p_value,
        adjusted_p_value=adjusted_p,
        significance_level=significance_level,
        flagged=adjusted_p < significance_level,
    )
