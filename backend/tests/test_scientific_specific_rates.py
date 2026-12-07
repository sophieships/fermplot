"""Fitted and mean rates on integrated biomass through the balance evaluator."""

import pytest

from app.schemas.balance_specs import BalanceRole
from app.services.reactor_inputs import Withdrawals
from app.services.reactor_record import WithdrawalSource
from app.services.scientific_balance import evaluate_balance
from app.services.scientific_methods import Observation
from tests.scientific_balance_fixtures import ACQUISITION, balance_spec, run_input
from tests.scientific_balance_fixtures import balance_value as _value
from tests.scientific_balance_fixtures import evaluate_run as _evaluate


def test_two_species_observations_have_a_mean_specific_rate_only():
    inputs = {
        "volume": [(0, 1), (3, 1)],
        "biomass": [(0, 3), (1.5, 3.75), (3, 4.5)],
        "species": [(0, 0), (3, 0.90)],
    }
    mean = _evaluate("mean_specific_rate:v1", inputs, gap=3, direction="formation")
    fitted = _evaluate("specific_rate:v1", inputs, gap=3, direction="formation")
    assert _value(mean) == pytest.approx(0.0800)
    assert (fitted.reason, fitted.value) == ("insufficient_observations", None)


def test_mean_specific_consumption_is_positive_and_counts_delivery():
    inputs = {
        "volume": [(0, 1), (3, 1)],
        "biomass": [(0, 3), (3, 4.5)],
        "species": [(0, 2), (3, 0.8)],
        "delivered": [(0, 0), (3, 0.6)],
    }
    result = _evaluate("mean_specific_rate:v1", inputs, gap=3, direction="consumption")
    assert _value(result) == pytest.approx(0.1600)


def test_mean_specific_consumption_carries_bounds_and_a_common_display_value():
    result = _evaluate(
        "mean_specific_rate:v1",
        {
            "volume": [(0, 1), (1, 1)],
            "biomass": [(0, 1), (1, 1)],
            "species": [
                (0, 2),
                Observation("residual", ACQUISITION, "good", 0.0001, 1, censoring="left"),
            ],
        },
        direction="consumption",
    )
    assert result.outcome == "bounded"
    assert result.value is None
    assert result.display_value == 2.0
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == pytest.approx((1.9999, 2.0))


def test_fitted_specific_rate_reads_exposure_at_species_observations():
    inputs = {
        "volume": [(0, 1), (3, 1)],
        "biomass": [(0, 3), (3, 4.5)],
        "species": [(0, 0), (1.5, 0.30), (3, 0.90)],
    }
    fitted = _evaluate("specific_rate:v1", inputs, gap=3, direction="formation")
    mean = _evaluate("mean_specific_rate:v1", inputs, gap=3, direction="formation")
    assert _value(fitted) == pytest.approx(0.080620155)
    assert _value(mean) == pytest.approx(0.0800)


def test_specific_rate_exposure_follows_the_lower_volume_after_a_sample():
    points: dict[BalanceRole, list[tuple[float, float]]] = {
        "volume": [(0, 1.0), (1, 1.0), (2, 0.5), (4, 0.5)],
        "biomass": [(0, 4.0), (4, 4.0)],
        "species": [(0, 0.0), (4, 4.0)],
    }
    inputs = {role: run_input(series) for role, series in points.items()}
    spec = balance_spec("mean_specific_rate:v1", inputs, gap=2, direction="formation")
    sample = Withdrawals(WithdrawalSource.SAMPLES, ((1, 0.5),))
    result = evaluate_balance(spec, inputs, withdrawals=sample)
    assert _value(result) == pytest.approx(
        (4.0 * 0.5 + 1.0 * 0.5) / (1 * (4.0 + 4.0) / 2 + 1 * (4.0 + 2.0) / 2 + 2 * (2.0 + 2.0) / 2)
    )
