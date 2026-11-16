import math

import numpy as np
import pytest

from app.services.growth_window import growth_window


def _noisy_exponential(rate, hours, points, seed):
    rng = np.random.default_rng(seed)
    time = np.linspace(0, hours, points)
    return time.tolist(), np.exp(rate * time + rng.normal(0, 0.02, points)).tolist()


def test_growth_window_is_the_shortest_span_in_which_the_fit_doubles():
    window = growth_window(
        [0, 1, 2, 3, 4, 5, 6], [1, 2, 4, 8, 16, 16, 16]
    )

    assert (window.start_hours, window.end_hours) == (0.0, 4.0)
    assert window.nonpositive_excluded == 0


def test_growth_window_skips_and_counts_nonpositive_biomass():
    time = list(range(12))
    biomass = [0.1 * math.exp(0.4 * min(hour, 7)) for hour in time]
    biomass[0] = 0

    window = growth_window(time, biomass)

    assert (window.start_hours, window.end_hours) == (1.0, 5.0)
    assert window.nonpositive_excluded == 1


def test_growth_window_needs_three_positive_points():
    window = growth_window([0, 4, 8, 12], [0.1, None, 0.4, -1.6])

    assert (window.start_hours, window.end_hours) == (None, None)
    assert window.nonpositive_excluded == 1


@pytest.mark.parametrize("points", [25, 721])
def test_flat_noisy_biomass_has_no_growth_window(points):
    for seed in range(20):
        window = growth_window(*_noisy_exponential(0.0, 24, points, seed))

        assert window.start_hours is None, seed


def test_growth_short_of_a_doubling_has_no_growth_window():
    time = list(range(10))
    biomass = [math.exp(math.log(1.9) * hour / 9) for hour in time]

    window = growth_window(time, biomass)

    assert window.start_hours is None


def test_slow_growth_over_a_long_run_has_a_growth_window():
    window = growth_window(*_noisy_exponential(0.03, 240, 241, 0))

    assert window.end_hours - window.start_hours >= math.log(2) / 0.035


def test_equally_steep_growth_windows_resolve_to_the_earliest():
    first = [2.0**hour for hour in range(5)]
    plateau = [16.0] * 5
    second = [16.0 * math.exp(math.log(2) * (1 + 1e-11) * step) for step in range(1, 5)]

    window = growth_window(list(range(14)), first + plateau + second)

    assert (window.start_hours, window.end_hours) == (0.0, 4.0)


def test_growth_window_does_not_depend_on_input_order():
    time = [0, 1, 2, 3, 4, 5, 6]
    biomass = [1, 2, 4, 8, 16, 16, 16]

    window = growth_window(time[::-1], biomass[::-1])

    assert (window.start_hours, window.end_hours) == (0.0, 4.0)


def test_growth_window_of_a_batch_curve_ends_before_the_plateau():
    time_hours = [float(hour) for hour in range(0, 68, 4)]
    od_600 = [0.13, 0.45, 1.54, 5.29, 15.9, 47.6, 95.2] + [
        99.2 + 4.0 * step for step in range(10)
    ]

    window = growth_window(time_hours, od_600)

    assert window.start_hours == 0
    assert window.end_hours <= 24
