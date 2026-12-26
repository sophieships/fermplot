"""Test for an outlying unit in a fitted study response."""

import math
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from scipy import stats

from app.services.effects.fit.ols import EffectsOLS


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
    if fit.sd == 0:
        return OutlierUnavailableReason.ZERO_RESIDUAL_SUM_OF_SQUARES
    df = fit.df - 1
    candidates = []
    for index, (unit_id, residual) in enumerate(residuals):
        if residual is None:
            continue
        remaining = fit.df - residual**2
        if remaining <= fit.df / 2:
            # Subtraction can erase the retained noise. A subnormal sum of squares
            # can also lose enough digits to change the decision.
            deleted_ss = fit.deleted_residual_sum_of_squares(index)
            if deleted_ss == 0:
                return OutlierUnavailableReason.EXACT_FIT_WITHOUT_ONE_UNIT
            variance = deleted_ss / df
            if variance < sys.float_info.min:
                _, deleted_sd = fit.deleted_error(index)
            else:
                deleted_sd = math.sqrt(variance)
            studentized = residual * (fit.sd / deleted_sd)
        else:
            studentized = residual * math.sqrt(df / remaining)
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
        significance_level=fit.test_level,
        flagged=adjusted_p < fit.test_level,
    )
