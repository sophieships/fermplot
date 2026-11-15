import math

import numpy as np
import pytest

from app.core.calculations import BioprocessCalculator


def _noisy_exponential(rate, hours, points, seed):
    rng = np.random.default_rng(seed)
    time = np.linspace(0, hours, points)
    return time.tolist(), np.exp(rate * time + rng.normal(0, 0.02, points)).tolist()


def test_growth_window_is_the_shortest_span_in_which_the_fit_doubles():
    window = BioprocessCalculator.growth_window(
        [0, 1, 2, 3, 4, 5, 6], [1, 2, 4, 8, 16, 16, 16]
    )

    assert (window.start_hours, window.end_hours) == (0.0, 4.0)
    assert window.nonpositive_excluded == 0


def test_growth_window_skips_and_counts_nonpositive_biomass():
    time = list(range(12))
    biomass = [0.1 * math.exp(0.4 * min(hour, 7)) for hour in time]
    biomass[0] = 0

    window = BioprocessCalculator.growth_window(time, biomass)

    assert (window.start_hours, window.end_hours) == (1.0, 5.0)
    assert window.nonpositive_excluded == 1


def test_growth_window_needs_three_positive_points():
    window = BioprocessCalculator.growth_window([0, 4, 8, 12], [0.1, None, 0.4, -1.6])

    assert (window.start_hours, window.end_hours) == (None, None)
    assert window.nonpositive_excluded == 1


@pytest.mark.parametrize("points", [25, 721])
def test_flat_noisy_biomass_has_no_growth_window(points):
    for seed in range(20):
        window = BioprocessCalculator.growth_window(*_noisy_exponential(0.0, 24, points, seed))

        assert window.start_hours is None, seed


def test_growth_short_of_a_doubling_has_no_growth_window():
    time = list(range(10))
    biomass = [math.exp(math.log(1.9) * hour / 9) for hour in time]

    window = BioprocessCalculator.growth_window(time, biomass)

    assert window.start_hours is None


def test_slow_growth_over_a_long_run_has_a_growth_window():
    window = BioprocessCalculator.growth_window(*_noisy_exponential(0.03, 240, 241, 0))

    assert window.end_hours - window.start_hours >= math.log(2) / 0.035


def test_equally_steep_growth_windows_resolve_to_the_earliest():
    first = [2.0**hour for hour in range(5)]
    plateau = [16.0] * 5
    second = [16.0 * math.exp(math.log(2) * (1 + 1e-11) * step) for step in range(1, 5)]

    window = BioprocessCalculator.growth_window(list(range(14)), first + plateau + second)

    assert (window.start_hours, window.end_hours) == (0.0, 4.0)


def test_growth_window_does_not_depend_on_input_order():
    time = [0, 1, 2, 3, 4, 5, 6]
    biomass = [1, 2, 4, 8, 16, 16, 16]

    window = BioprocessCalculator.growth_window(time[::-1], biomass[::-1])

    assert (window.start_hours, window.end_hours) == (0.0, 4.0)


def test_peak_detection_simple_case():
    time = [0, 1, 2, 3, 4, 5, 6, 7, 8]
    values = [1, 2, 5, 3, 1, 4, 7, 2, 1]

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    assert len(result["peak_times"]) > 0
    assert len(result["peak_values"]) > 0
    assert len(result["peak_indices"]) > 0

    mean_value = np.mean(values)
    for peak_value in result["peak_values"]:
        assert peak_value >= mean_value


def test_peak_detection_no_peaks():
    time = [0, 1, 2, 3, 4]
    values = [1, 2, 3, 4, 5]

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    assert isinstance(result["peak_times"], list)
    assert isinstance(result["peak_values"], list)
    assert isinstance(result["peak_indices"], list)


def test_peak_detection_insufficient_data():
    time = [0, 1]
    values = [1, 2]

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    assert result["peak_times"] == []
    assert result["peak_values"] == []
    assert result["peak_indices"] == []


def test_peak_detection_with_none_values():
    time = [0, 1, 2, 3, 4, 5]
    values = [1, None, 5, 3, None, 2]

    calc = BioprocessCalculator()
    result = calc.detect_peaks(time, values)

    assert isinstance(result["peak_times"], list)
    assert isinstance(result["peak_values"], list)
    assert isinstance(result["peak_indices"], list)


def test_bioprocess_calculator_integration():
    time_hours = [0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52, 56, 60, 64]

    od_600 = [
        0.13,
        0.45,
        1.54,
        5.29,
        15.9,
        47.6,
        95.2,
        99.2,
        103.2,
        107.2,
        111.2,
        115.2,
        119.2,
        123.2,
        127.2,
        131.2,
        135.2,
    ]

    calc = BioprocessCalculator()

    window = calc.growth_window(time_hours, od_600)
    assert window.start_hours == 0
    assert window.end_hours <= 24

    peaks_result = calc.detect_peaks(time_hours, od_600)
    assert isinstance(peaks_result["peak_times"], list)
    assert isinstance(peaks_result["peak_values"], list)
