"""Test for an outlying unit in a fitted study response."""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from scipy import stats

from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.tolerances import ZERO_VARIANCE_RATIO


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
    fit: EffectsOLS,
) -> OutlierTest | OutlierUnavailableReason:
    """Return the outlier test or the reason it is unavailable."""
    if fit.df < 2:
        return OutlierUnavailableReason.INSUFFICIENT_RESIDUAL_DF
    if fit.zero_variance:
        return OutlierUnavailableReason.ZERO_RESIDUAL_SUM_OF_SQUARES
    df = fit.df - 1
    count, best = 0, None
    near_floor = fit.sd <= 2 * ZERO_VARIANCE_RATIO * fit.spread
    for index, (unit_id, residual) in enumerate(residuals):
        if residual is None:
            continue
        count += 1
        remaining = fit.df - residual**2
        if remaining <= fit.df / 2 or near_floor:
            deleted_sd = fit.deleted_error(index)
            if not deleted_sd:
                return OutlierUnavailableReason.EXACT_FIT_WITHOUT_ONE_UNIT
            studentized = residual * (fit.sd / deleted_sd)
        else:
            studentized = residual * math.sqrt(df / remaining)
        if not math.isfinite(studentized):
            raise OverflowError("studentized residual exceeds the reported scale")
        if best is None or abs(studentized) > abs(best[1]):
            best = unit_id, studentized, index
    if best is None:
        return OutlierUnavailableReason.NO_DEFINED_RESIDUALS
    unit_id, studentized, _ = best
    t = abs(studentized)
    p_value = (
        2 * math.atan2(1, t) / math.pi
        if df == 1
        else (1 / (h := math.hypot(t, math.sqrt(2)))) / (h / 2 + t / 2)
        if df == 2
        else 2 * float(stats.t.sf(t, df))
    )
    adjusted_p = min(1.0, count * p_value)
    return OutlierTest(
        unit_id, studentized, df, p_value, adjusted_p, fit.test_level, adjusted_p < fit.test_level
    )
