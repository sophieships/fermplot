"""Growth-rate analysis: the window search chooses the interval, ``rate:v1`` the number."""

from __future__ import annotations

import math
import statistics

import numpy as np
import pytest

from app.core.calculations import BioprocessCalculator
from app.services.analysis_methods import GrowthMethod


def _growth(time, values):
    result = GrowthMethod(BioprocessCalculator()).run(
        {
            "biomass": {
                "code": "biomass",
                "times": time,
                "values": values,
                "measurement_ids": [],
                "display_name": "Biomass",
                "unit": "g/L",
                "units": ["g/L"],
                "method": None,
                "basis": None,
                "qualities": ["good"] * len(values),
                "measurement_type_id": None,
                "run_id": None,
            }
        }
    )
    (spec,) = result.result_specs
    return spec


def _noisy_growth_rates(rate, hours, points, *, runs=20):
    rates = []
    for seed in range(runs):
        rng = np.random.default_rng(seed)
        time = np.linspace(0, hours, points)
        values = np.exp(rate * time + rng.normal(0, 0.02, points))
        rates.append(_growth(time.tolist(), values.tolist())["scalar_outputs"]["growth_rate"])
    return rates


@pytest.mark.parametrize("points", [25, 241, 721])
def test_growth_rate_of_noisy_exponential_biomass_does_not_depend_on_sampling_rate(points):
    rates = _noisy_growth_rates(0.2, 24, points)

    assert statistics.median(rates) == pytest.approx(0.2, rel=0.06)
    assert max(rates) == pytest.approx(0.2, rel=0.1)


def test_slow_growth_over_a_long_run_is_reported():
    rates = _noisy_growth_rates(0.03, 240, 241)

    assert statistics.median(rates) == pytest.approx(0.03, rel=0.06)


@pytest.mark.parametrize("points", [25, 721])
def test_flat_noisy_biomass_reports_no_growth_rate(points):
    rng = np.random.default_rng(0)
    time = np.linspace(0, 24, points)

    spec = _growth(time.tolist(), np.exp(rng.normal(0, 0.02, points)).tolist())

    assert spec["scalar_outputs"] == {
        "growth_rate": None,
        "r_squared": None,
        "doubling_time": None,
        "variable_used": "Biomass",
    }
    assert spec["window_outputs"]["exponential_phase"] == [None, None]
    assert [warning["code"] for warning in spec["warnings"]] == ["no_exponential_window"]


def test_too_few_points_report_sparse_data_and_no_window():
    spec = _growth([0.0, 4.0], [0.1, 0.4])

    assert spec["scalar_outputs"]["growth_rate"] is None
    assert [warning["code"] for warning in spec["warnings"]] == [
        "sparse_data",
        "no_exponential_window",
    ]


def test_growth_rate_reports_the_window_and_what_the_search_excluded():
    time = [float(hour) for hour in range(12)]
    values = [0.1 * math.exp(0.4 * min(hour, 7)) for hour in time]
    values[0] = 0.0

    spec = _growth(time, values)

    assert spec["scalar_outputs"]["growth_rate"] == pytest.approx(0.4, rel=1e-12)
    assert spec["scalar_outputs"]["doubling_time"] == pytest.approx(math.log(2) / 0.4)
    assert spec["window_outputs"]["exponential_phase"] == [1.0, 5.0]
    diagnostics = spec["window_outputs"]["diagnostics"]
    assert diagnostics["search_nonpositive_excluded"] == 1
    assert diagnostics["rate"]["n"] == 5
    assert diagnostics["rate"]["accounting"]["included"] == 5
    assert diagnostics["rate"]["accounting"]["outside_window"] == 7
    assert spec["warnings"] == []
