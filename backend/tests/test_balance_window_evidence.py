"""Balance evidence at the effective reading and withdrawal boundaries."""

from uuid import uuid4

import pytest

from app.core.sample_order import SampleOrder
from app.core.withdrawal_kinds import WithdrawalKind
from app.services.balance.run_facts import SampleFacts
from app.services.scientific_methods import Observation
from tests.scientific_balance_fixtures import (
    ACQUISITION,
    NET,
    YIELD,
    balance_spec,
    evaluate_fixture,
    evaluate_run,
    run_input,
)

pytestmark = pytest.mark.reference


def _draw(time, volume, kind=WithdrawalKind.ANALYTICAL_SAMPLE):
    return SampleFacts(uuid4(), str(time), time, volume, kind)


def _yield(*samples, counter=False, order=None, extra=(), window=None):
    inputs = {
        "volume": run_input([(0, 1), (5, 1.5), (10, 2)]),
        "formed_concentration": run_input([(0, 0), (5, 1), (10, 2), *extra]),
        "consumed_concentration": run_input([(0, 10), (5, 6), (10, 3)]),
        "consumed_delivered": run_input([(0, 0), (10, 6)]),
    }
    if counter:
        inputs["sampled_volume"] = run_input([(0, 0), (10, 0)])
    return evaluate_fixture(
        balance_spec(YIELD, inputs, gap=10, window=window),
        inputs,
        samples=samples,
        sample_order=order,
    )


def test_a_missing_final_volume_never_erases_a_partial_harvest():
    result = _yield(
        _draw(5, 200, WithdrawalKind.PARTIAL_HARVEST),
        _draw(12, None, WithdrawalKind.FINAL_HARVEST),
        counter=True,
    )
    # Product 4 + 0.2 g. Substrate 10 + 6 - 6 - 1.2 g.
    assert result.value == pytest.approx(0.47727272727)
    assert result.actual_end_hours == 10


@pytest.mark.parametrize("time", [None, 5])
def test_sampling_counter_cannot_replace_a_missing_partial_harvest(time):
    result = _yield(_draw(time, None, WithdrawalKind.PARTIAL_HARVEST), counter=True)
    assert (result.value, result.role) == (None, "partial_harvest")


def test_draws_outside_the_shared_readings_do_not_change_yield():
    result = _yield(_draw(11, 10), _draw(12, None))
    assert result.value == pytest.approx(0.4)
    assert result.withdrawal_source == "samples"


def test_missing_draws_follow_the_reading_order_and_untimed_draws_remain_unresolved():
    known = _draw(5, 200)
    before = _yield(known, _draw(10, None), order=SampleOrder.BEFORE)
    assert before.value == pytest.approx(0.47727272727)
    for time in (10, None):
        after = _yield(known, _draw(time, None), order=SampleOrder.AFTER)
        assert (after.value, after.reason) == (None, "analytical_withdrawal_missing")


def test_product_limit_after_the_final_harvest_cannot_block_yield():
    limit = Observation("late", ACQUISITION, "good", 0.1, 12, censoring="left")
    result = _yield(_draw(10, 2000, WithdrawalKind.FINAL_HARVEST), extra=[limit])
    assert result.value == pytest.approx(0.4)
    assert result.accounting["formed_concentration"].outside_window == 1


def test_a_window_wholly_after_the_final_harvest_has_no_shared_interval():
    result = _yield(
        _draw(5, 1500, WithdrawalKind.FINAL_HARVEST),
        window={"kind": "interval", "start_hours": 6, "end_hours": 10},
    )
    assert (result.value, result.reason) == (None, "no_shared_interval")


def test_net_formation_does_not_stop_early_at_two_grams():
    limit = Observation("end", ACQUISITION, "good", 0.1, 24, censoring="left")
    result = evaluate_run(
        NET, {"volume": [(0, 1), (24, 1)], "concentration": [(0, 0), (12, 2), limit]}, gap=24
    )
    assert (result.value, result.reason, result.time_hours) == (None, "result_censored", 24)


@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_specific_formation_cannot_shift_a_censored_opening_to_twelve_hours(method):
    limit = Observation("opening", ACQUISITION, "good", 0.1, 0, censoring="left")
    result = evaluate_run(
        method,
        {
            "volume": [(0, 1), (24, 1)],
            "biomass": [(0, 1), (12, 1), (18, 1), (24, 1)],
            "species": [limit, (12, 2), (18, 3), (24, 4)],
        },
        gap=24,
        direction="formation",
    )
    # Dropping the opening would report 2 g per 12 g·h.
    assert (result.value, result.reason, result.time_hours) == (None, "result_censored", 0)
