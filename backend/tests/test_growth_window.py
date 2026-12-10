import math

import numpy as np
import pytest

from app.services.growth_window import growth_window


def _noisy_exponential(rate, hours, points, seed):
    rng = np.random.default_rng(seed)
    time = np.linspace(0, hours, points)
    return time.tolist(), np.exp(rate * time + rng.normal(0, 0.02, points)).tolist()


def _noisy_logistic(rng, points, decimals=None):
    hours = rng.uniform(12, 48)
    time = np.sort(rng.uniform(0, hours, points))
    if decimals is not None:
        time = np.round(time, decimals)
    initial = rng.uniform(0.05, 0.5)
    capacity = initial * rng.uniform(4, 200)
    midpoint = rng.uniform(0.2, 0.8) * hours
    rate = rng.uniform(0.15, 1.0)
    clean = initial + (capacity - initial) / (1 + np.exp(-rate * (time - midpoint)))
    return time.tolist(), (clean * np.exp(rng.normal(0, rng.uniform(0.01, 0.15), points))).tolist()


def _contract_window(time, biomass):
    """The rule in run-data.md, "Growth rate window", fitted one whole window at a time."""
    points = sorted((t, x) for t, x in zip(time, biomass, strict=True) if x > 0)
    t_all = np.array([t for t, _ in points])
    y_all = np.log([x for _, x in points])
    hours = sorted(set(t_all.tolist()))
    candidates = []
    for index, start in enumerate(hours):
        for end in hours[index:]:
            inside = (t_all >= start) & (t_all <= end)
            if inside.sum() < min(5, len(points)):
                continue
            dt = t_all[inside] - t_all[inside].mean()
            dy = y_all[inside] - y_all[inside].mean()
            if dt @ dt == 0:
                continue
            slope = (dt @ dy) / (dt @ dt)
            if slope * (end - start) >= math.log(2):
                if (dt @ dy) ** 2 / ((dt @ dt) * (dy @ dy)) >= 0.95:
                    candidates.append((slope, start, end))
                break
    if not candidates:
        return None, None
    steepest = max(slope for slope, _, _ in candidates)
    _, start, end = next(c for c in candidates if c[0] >= steepest * (1 - 1e-9))
    return start, end


def test_growth_window_is_the_shortest_span_in_which_the_fit_doubles():
    window = growth_window([0, 1, 2, 3, 4, 5, 6], [1, 2, 4, 8, 16, 16, 16])

    assert (window.start_hours, window.end_hours) == (0.0, 4.0)
    assert window.nonpositive_excluded == 0


def test_four_exponential_readings_after_hour_zero_flag_the_first_reading():
    window = growth_window([-1, 0, 1, 2, 3, 4], [0, 1.5, 2, 4, 8, 16])

    assert (window.start_hours, window.end_hours) == (0.0, 4.0)
    assert window.starts_at_first_reading


def test_each_start_searches_for_its_own_shortest_doubling_window():
    window = growth_window(list(range(7)), [2.0**power for power in (8, 0, 1, 2, 3, 4, 7)])

    assert (window.start_hours, window.end_hours) == (1.0, 5.0)
    assert not window.starts_at_first_reading


@pytest.mark.parametrize("hour_zero", [(1.0, 4.0), (4.0, 1.0)])
def test_readings_at_one_time_enter_and_leave_a_window_together(hour_zero):
    window = growth_window([0, 0, 1, 2, 3, 4, 5], [*hour_zero, 2.0, 4.0, 8.0, 16.0, 32.0])

    assert (window.start_hours, window.end_hours) == (1.0, 5.0)


def test_the_search_agrees_with_the_contract_rule_on_noisy_logistic_curves():
    rng = np.random.default_rng(5)
    for curve in range(400):
        decimals = 0 if curve % 4 == 0 else None
        time, biomass = _noisy_logistic(rng, int(rng.integers(10, 40)), decimals)

        window = growth_window(time, biomass)

        assert (window.start_hours, window.end_hours) == _contract_window(time, biomass), curve


@pytest.mark.parametrize("decimals", [None, 1])
@pytest.mark.parametrize("seed", [1, 4])
def test_the_search_agrees_with_the_contract_rule_on_dense_curves(seed, decimals):
    time, biomass = _noisy_logistic(np.random.default_rng(seed), 400, decimals)

    window = growth_window(time, biomass)

    assert window.start_hours is not None
    assert (window.start_hours, window.end_hours) == _contract_window(time, biomass)


def test_a_long_clean_series_gets_its_window_within_the_search_budget():
    time = np.linspace(0.0, 48.0, 60_000)
    biomass = 0.05 * np.exp(0.5 * np.minimum(time, 24.0))

    window = growth_window(time.tolist(), biomass.tolist())

    assert not window.budget_exceeded
    assert window.start_hours == 0.0
    assert window.end_hours == pytest.approx(math.log(2) / 0.5, abs=time[1])


@pytest.mark.parametrize(
    ("budget", "expected"),
    [(4, (True, None, None)), (5, (False, 0.0, 4.0))],
)
def test_two_pruning_bounds_and_one_window_fit_use_five_checks(monkeypatch, budget, expected):
    monkeypatch.setattr("app.services.growth_window.WINDOW_CHECK_BUDGET", budget)

    window = growth_window([0, 1, 2, 3, 4], [1, 2, 4, 8, 16])

    assert (window.budget_exceeded, window.start_hours, window.end_hours) == expected


@pytest.mark.parametrize(
    "log_biomass",
    [
        np.random.default_rng(2402).normal(0.0, 0.5, 20_000),
        0.69 * (np.arange(20_000) % 20) / 19,
    ],
    ids=["noise", "sawtooth"],
)
def test_a_long_scattered_series_stops_at_the_search_budget(log_biomass):
    time = np.linspace(0.0, 48.0, log_biomass.size)

    window = growth_window(time.tolist(), np.exp(log_biomass).tolist())

    assert window.budget_exceeded
    assert (window.start_hours, window.end_hours) == (None, None)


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
    od_600 = [0.13, 0.45, 1.54, 5.29, 15.9, 47.6, 95.2] + [99.2 + 4.0 * step for step in range(10)]

    window = growth_window(time_hours, od_600)

    assert window.start_hours == 0
    assert window.end_hours <= 24
