"""Slope uncertainty of ``rate:v1``: standard error, its gate and the read-side interval."""

import math
import random
from fractions import Fraction

import pytest

from app.schemas.rate_interval import rate_interval
from app.schemas.retained_inputs import RetainedScalarResult
from app.services.scientific_methods import Outcome, ReasonCode, evaluate
from tests.test_scientific_methods import _input, _rate_spec, _timed


def _rate(points, fit="linear"):
    return evaluate(_rate_spec(fit), _input(_timed(points)))


def _autocorrelation(points):
    """Lag-1 residual autocorrelation by rational normal equations, in (time, value) order."""
    n = len(points)
    mean_x = Fraction(sum(Fraction(x) for x, _ in points), n)
    mean_y = Fraction(sum(Fraction(y) for _, y in points), n)
    slope = sum((Fraction(x) - mean_x) * (Fraction(y) - mean_y) for x, y in points) / sum(
        (Fraction(x) - mean_x) ** 2 for x, _ in points
    )
    residuals = [Fraction(y) - mean_y - slope * (Fraction(x) - mean_x) for x, y in sorted(points)]
    return float(
        sum(a * b for a, b in zip(residuals, residuals[1:], strict=False))
        / sum(e * e for e in residuals)
    )


@pytest.mark.reference
def test_a_hand_computed_fit_reports_its_standard_error_and_interval():
    fit_result = _rate([(0, 0), (1, 1), (2, 1), (3, 2)])
    fit = fit_result.fit
    # Sxx = 5, Sxy = 3, Syy = 2: slope 3/5, RSS = 2 - 9/5 = 1/5, variance 1/5 / 2 / 5 = 1/50.
    assert fit_result.value == 0.6
    assert fit.standard_error == pytest.approx(math.sqrt(1 / 50), rel=1e-15)
    assert fit.degrees_of_freedom == 2
    # Residuals -0.1, 0.3, -0.3, 0.1: lagged sum -0.03 - 0.09 - 0.03 = -0.15 over 0.2.
    assert fit.residual_autocorrelation == -0.75
    assert fit.standard_error_reason is None
    interval = rate_interval(RetainedScalarResult.from_result(fit_result))
    assert interval is not None
    # With two degrees of freedom the quantile has the closed form (2p - 1) / sqrt(2p(1 - p)).
    quantile = 0.95 / math.sqrt(2 * 0.975 * 0.025)
    half_width = quantile * math.sqrt(1 / 50)
    assert interval.interval_low == pytest.approx(0.6 - half_width, abs=1e-9)
    assert interval.interval_high == pytest.approx(0.6 + half_width, abs=1e-9)


def test_a_log_fit_measures_scatter_in_log_space():
    values = [math.exp(v) for v in (0, 1, 1, 2)]
    fit = _rate(list(zip(range(4), values, strict=True)), "log_linear").fit
    assert fit.standard_error == pytest.approx(math.sqrt(1 / 50), rel=1e-12)
    assert fit.degrees_of_freedom == 2


@pytest.mark.reference
def test_two_distinct_times_withhold_uncertainty_even_when_a_reading_repeats():
    result = _rate([(0, 1), (0, 1), (1, 2)], "log_linear")
    assert result.value == pytest.approx(0.69314718056)
    assert result.fit.standard_error is None
    assert result.fit.standard_error_reason == "insufficient_distinct_times"
    interval = rate_interval(RetainedScalarResult.from_result(result))
    assert interval is not None
    assert (interval.interval_low, interval.interval_high) == (None, None)


def test_two_observations_have_no_slope_and_no_standard_error():
    result = _rate([(0, 1), (1, 2)])
    assert (result.outcome, result.reason) == (
        Outcome.MISSING,
        ReasonCode.INSUFFICIENT_RATE_OBSERVATIONS,
    )
    fit = result.fit
    assert (fit.standard_error, fit.degrees_of_freedom, fit.residual_autocorrelation) == (
        None,
        None,
        None,
    )
    assert fit.standard_error_reason == "fit_unavailable"


@pytest.mark.parametrize(
    "points",
    [
        [(0, 1), (1, 3), (2, 5), (3, 7)],
        [(0, 5), (1, 5), (3, 5)],
    ],
)
def test_an_exact_line_has_a_zero_standard_error_and_no_autocorrelation(points):
    fit = _rate(points).fit
    assert fit.standard_error == 0
    assert fit.residual_autocorrelation is None
    assert fit.standard_error_reason is None
    assert fit.degrees_of_freedom == len(points) - 2


def test_serially_correlated_residuals_withhold_the_standard_error():
    points = [(t, 2 * t + math.sin(2 * math.pi * t / 100)) for t in range(200)]
    result = _rate(points)
    fit = result.fit
    assert result.value == pytest.approx(2, abs=0.01)
    assert fit.standard_error is None
    assert fit.standard_error_reason == "autocorrelated_residuals"
    assert fit.residual_autocorrelation == pytest.approx(_autocorrelation(points), rel=1e-12)
    assert fit.residual_autocorrelation > 2 / math.sqrt(200)
    assert fit.degrees_of_freedom == 198


def test_alternating_residuals_keep_the_standard_error():
    points = [(t, 2 * t + (-1) ** t) for t in range(200)]
    fit = _rate(points).fit
    assert fit.residual_autocorrelation == pytest.approx(_autocorrelation(points), rel=1e-12)
    assert fit.residual_autocorrelation < -0.9
    assert fit.standard_error_reason is None
    # The residuals are +-1 to within the fitted tilt: RSS is close to 200.
    sxx = sum((t - 99.5) ** 2 for t in range(200))
    assert fit.standard_error == pytest.approx(math.sqrt(200 / 198 / sxx), rel=1e-3)


def test_the_fit_does_not_depend_on_arrival_order():
    generator = random.Random(2072)
    points = [(t / 4, 0.3 * t + generator.gauss(0, 1)) for t in range(60)]
    shuffled = points[:]
    generator.shuffle(shuffled)
    assert _rate(shuffled).fit == _rate(points).fit == _rate(points[::-1]).fit
    assert _rate(points).fit.residual_autocorrelation == _autocorrelation(points)


def test_observations_at_one_time_are_ordered_by_value():
    tied = [(0, 0), (1, 3), (1, 0), (2, 2), (3, 4)]
    swapped = [(0, 0), (1, 0), (1, 3), (2, 2), (3, 4)]
    assert _rate(tied).fit == _rate(swapped).fit == _rate(tied[::-1]).fit
    assert _rate(tied).fit.residual_autocorrelation == _autocorrelation(swapped)


def test_the_interval_covers_the_true_slope_at_its_nominal_rate():
    generator = random.Random(20661109)
    true_slope, covered = 0.35, 0
    for _ in range(400):
        points = [(t, math.exp(-1 + true_slope * t + generator.gauss(0, 0.1))) for t in range(6)]
        scalar = RetainedScalarResult.from_result(_rate(points, "log_linear"))
        interval = rate_interval(scalar)
        covered += interval.interval_low <= true_slope <= interval.interval_high
    assert 0.92 * 400 <= covered <= 0.98 * 400


def test_a_withheld_standard_error_has_no_interval():
    withheld = RetainedScalarResult.from_result(
        _rate([(t, 2 * t + math.sin(2 * math.pi * t / 100)) for t in range(200)])
    )
    assert rate_interval(withheld).model_dump() == {"interval_low": None, "interval_high": None}
    unavailable = RetainedScalarResult.from_result(_rate([(0, 1), (1, 2)]))
    assert rate_interval(unavailable).model_dump() == {"interval_low": None, "interval_high": None}
