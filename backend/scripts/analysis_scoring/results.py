"""Per-run outcomes and the definition of a scored quantity."""

from collections.abc import Callable
from dataclasses import dataclass

from app.schemas.rate_interval import slope_interval
from app.services.scientific_balance_results import BalanceResult
from app.services.scientific_methods import Outcome, RateScalarResult, ScalarResult
from scripts.analysis_scoring.corpus import CorpusRun


@dataclass(frozen=True, slots=True)
class Measured:
    """The product's value for one run and, for a relative-error quantity, its truth."""

    value: float
    truth: float | None = None


@dataclass(frozen=True, slots=True)
class Interval:
    """The product's 95% interval for one run and the truth it should hold."""

    low: float
    high: float
    truth: float

    @property
    def covers(self) -> bool:
        """Whether the truth lies in the closed interval."""
        return self.low <= self.truth <= self.high


@dataclass(frozen=True, slots=True)
class Refused:
    """The run should have a value and the product gave none, with the product's reason."""

    reason: str


RunScore = Measured | Interval | Refused | None


@dataclass(frozen=True, slots=True)
class Quantity:
    """One scored row: relative error against truth, a bound, or interval coverage.

    A bound sets ``ceiling``. A coverage quantity sets ``coverage`` and scores ``Interval``.
    """

    key: str
    score: Callable[[CorpusRun], RunScore]
    ceiling: float | None = None
    coverage: bool = False


def rate_coverage(result: ScalarResult | BalanceResult, truth: float) -> Interval | Refused:
    """Score the product's 95% Student t interval or return its refusal reason."""
    if result.outcome is not Outcome.VALUE:
        return Refused(str(result.reason))
    fit = result.fit if isinstance(result, (RateScalarResult, BalanceResult)) else None
    if fit is None:
        raise ValueError(f"{result.method}: missing rate fit evidence")
    interval = slope_interval(result.value, fit.standard_error, fit.degrees_of_freedom)
    low, high = interval.interval_low, interval.interval_high
    if low is None or high is None:
        return Refused(fit.standard_error_reason or "non_finite_value")
    return Interval(low, high, truth)
