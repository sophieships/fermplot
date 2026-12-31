"""Growth suggestion: the window search chooses the interval, ``rate:v1`` the number."""

from __future__ import annotations

import math
import statistics

import numpy as np
import pytest

from scripts.analysis_scoring.growth_suggestion import SuggestionPoint, suggest_growth


def _suggest(time, values, qualities=None, *, selected=("good",)):
    qualities = qualities or ["good"] * len(values)
    return suggest_growth(
        [SuggestionPoint(*point) for point in zip(time, values, qualities, strict=True)],
        selected,
    )


def _noisy_growth_rates(rate, hours, points, *, runs=20):
    rates = []
    for seed in range(runs):
        rng = np.random.default_rng(seed)
        time = np.linspace(0, hours, points)
        values = np.exp(rate * time + rng.normal(0, 0.02, points))
        rates.append(_suggest(time.tolist(), values.tolist()).rate.value)
    return rates


def _plateauing_growth():
    time = [float(hour) for hour in range(12)]
    return time, [0.1 * math.exp(0.4 * min(hour, 7)) for hour in time]


@pytest.mark.parametrize("points", [25, 241, 721])
def test_growth_rate_of_noisy_exponential_biomass_does_not_depend_on_sampling_rate(points):
    rates = _noisy_growth_rates(0.2, 24, points)

    assert statistics.median(rates) == pytest.approx(0.2, rel=0.06)
    assert max(rates) == pytest.approx(0.2, rel=0.1)


def test_slow_growth_over_a_long_run_is_reported():
    rates = _noisy_growth_rates(0.03, 240, 241)

    assert statistics.median(rates) == pytest.approx(0.03, rel=0.06)


@pytest.mark.parametrize("points", [25, 721])
def test_flat_noisy_biomass_has_no_window_and_no_rate(points):
    rng = np.random.default_rng(0)
    time = np.linspace(0, 24, points)

    suggestion = _suggest(time.tolist(), np.exp(rng.normal(0, 0.02, points)).tolist())

    assert (suggestion.window.start_hours, suggestion.window.end_hours) == (None, None)
    assert suggestion.rate is None


def test_too_few_points_have_no_window_and_no_rate():
    suggestion = _suggest([0.0, 4.0], [0.1, 0.4])

    assert (suggestion.window.start_hours, suggestion.window.end_hours) == (None, None)
    assert suggestion.rate is None


def test_suggestion_reports_the_window_and_what_the_search_excluded():
    time, values = _plateauing_growth()
    values[0] = 0.0

    suggestion = _suggest(time, values)

    assert suggestion.rate.value == pytest.approx(0.4, rel=1e-9)
    assert (suggestion.window.start_hours, suggestion.window.end_hours) == (1.0, 5.0)
    assert suggestion.window.nonpositive_excluded == 1
    assert suggestion.rate.fit.n == 5
    assert suggestion.rate.accounting.included == 5
    assert suggestion.rate.accounting.outside_window == 7


def test_a_point_of_an_unselected_quality_is_left_out_of_the_search_and_counted():
    time, values = _plateauing_growth()
    values[2] = 50.0
    qualities = ["good"] * len(time)
    qualities[2] = "suspect"

    good_only = _suggest(time, values, qualities)
    with_suspect = _suggest(time, values, qualities, selected=("good", "suspect"))

    assert good_only.rate.value == pytest.approx(0.4, rel=1e-9)
    assert (good_only.window.start_hours, good_only.window.end_hours) == (0.0, 5.0)
    assert good_only.rate.accounting.quality_excluded == 1
    assert good_only.rate.accounting.included == 5
    assert (with_suspect.window.start_hours, with_suspect.window.end_hours) == (3.0, 7.0)


def test_a_point_without_a_number_is_counted_as_missing_inside_the_window():
    time, values = _plateauing_growth()
    values[2] = None

    suggestion = _suggest(time, values)

    assert suggestion.rate.value == pytest.approx(0.4, rel=1e-9)
    assert (suggestion.window.start_hours, suggestion.window.end_hours) == (0.0, 5.0)
    assert suggestion.rate.accounting.missing_value == 1
    assert suggestion.rate.accounting.included == 5
