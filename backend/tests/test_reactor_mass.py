"""Mass closure on a hand-built fed-batch from 0 to 10 h.

Start mass 1,000 g; 500 g of solutions; net oxygen uptake 40 g; net carbon dioxide
release 55 g; one 0.06 L sample at 1,030 g/L, which is 61.8 g; 20 g of water removed. The
calculated end mass is 1,000 + 500 + 40 − 55 − 61.8 − 20 = 1,403.2 g, which the scale reads.
"""

import pytest

from app.services.balance.kernel import (
    Channel,
    ControllerVolume,
    Coverage,
    DensityConstant,
    DensitySeries,
    MassClosure,
    MeasuredVolume,
    ReactorRecord,
    ReconstructedVolume,
    Refusal,
    RefusalReason,
    SampleOrder,
    Series,
    VolumeReading,
    VolumeSource,
    WeightOverDensity,
    WithdrawalSource,
    mass_closure,
)

SIX_PLACES = 5e-7
DENSITY = DensityConstant(1030.0, "pycnometer, 2026-11-20")
SCALE = WeightOverDensity(Series([0, 10], [1000.0, 1403.2]), DENSITY)
SOLUTIONS = {"feed": (0.0, 450.0), "base": (0.0, 40.0), "antifoam": (0.0, 10.0)}


def _ramp(start, end):
    return Series([0, 10], [start, end])


WATER = _ramp(0.0, 20.0)


def _close(
    *,
    volume=SCALE,
    feed_g=450.0,
    evaporation=WATER,
    gas=("oxygen", "carbon_dioxide"),
    uptake_g=40.0,
    release_g=55.0,
    absent=(),
    density=None,
    withdrawals=((5, 0.06),),
    sampled=None,
    sample_order=SampleOrder.BEFORE,
):
    solutions = {**SOLUTIONS, "feed": (0.0, feed_g)}
    exchange = {"oxygen": _ramp(0.0, uptake_g), "carbon_dioxide": _ramp(0.0, release_g)}
    record = ReactorRecord(
        volume=volume,
        concentrations_g_per_l={},
        sampled_volume_l=sampled,
        withdrawals=withdrawals,
        sample_order=sample_order,
    )
    return mass_closure(
        record,
        0,
        10,
        delivered_g={name: _ramp(*grams) for name, grams in solutions.items()},
        gas_exchange_g={name: exchange[name] for name in gas},
        absent=set(absent),
        evaporation=evaporation,
        density=density,
        max_bracket_gap_hours=10,
    )


def _value(result):
    assert isinstance(result, MassClosure), result
    return result


@pytest.mark.reference
def test_every_stream_given_closes_at_one_with_nothing_unaccounted():
    result = _value(_close())
    assert result.sampled_g == pytest.approx(61.8)
    assert result.calculated_end_mass_g == pytest.approx(1403.2)
    assert result.closure == pytest.approx(1.0)
    assert result.unaccounted_g == pytest.approx(0.0, abs=1e-9)
    assert (result.coverage, result.missing_terms) == (Coverage.COMPLETE, ())
    assert result.withdrawal_source is WithdrawalSource.SAMPLES
    assert result.volume_source is VolumeSource.WEIGHT_OVER_DENSITY


@pytest.mark.parametrize(
    ("order", "sampled_g"),
    [(SampleOrder.BEFORE, 51.5), (SampleOrder.AFTER, 103.0)],
)
def test_listed_samples_count_between_the_mass_readings(order, sampled_g):
    result = _value(_close(withdrawals=((0, 0.05), (10, 0.1)), sample_order=order))
    assert result.sampled_g == pytest.approx(sampled_g)


def test_water_left_out_reads_high_by_exactly_the_evaporated_mass():
    result = _value(_close(evaporation=0.0))
    assert result.closure == pytest.approx(1.014253, abs=SIX_PLACES)
    assert result.unaccounted_g == pytest.approx(20.0)
    end_plus_out = (
        result.measured_end_mass_g + result.net_carbon_dioxide_release_g + result.sampled_g
    )
    start_plus_in = (
        result.start_mass_g + sum(result.delivered_g.values()) + result.net_oxygen_uptake_g
    )
    assert end_plus_out / start_plus_in == pytest.approx(0.987013, abs=SIX_PLACES)


def test_a_feed_total_two_percent_low_reads_low_with_its_missing_grams():
    result = _value(_close(feed_g=440.0))
    assert result.closure == pytest.approx(0.992873, abs=SIX_PLACES)
    assert result.unaccounted_g == pytest.approx(-10.0)


@pytest.mark.parametrize(
    "volume",
    [
        ControllerVolume(Series([0, 10], [1.0, 1.4])),
        ReconstructedVolume(Series([0, 10], [1.0, 1.4]), "not_counted"),
    ],
)
def test_a_volume_calculated_from_the_ledger_is_refused(volume):
    assert _close(volume=volume, density=DENSITY) == Refusal(
        RefusalReason.END_MASS_NOT_INDEPENDENT, Channel.VOLUME
    )


def test_an_ungassed_measured_volume_times_its_density_closes_at_one():
    litres = MeasuredVolume(
        Series([0, 10], [1000 / 1030, 1403.2 / 1030]), VolumeReading.UNGASSED_VOLUME
    )
    result = _value(_close(volume=litres, density=DENSITY))
    assert (result.start_mass_g, result.measured_end_mass_g) == pytest.approx((1000, 1403.2))
    assert result.closure == pytest.approx(1.0)
    assert result.volume_source is VolumeSource.MEASURED


def test_a_gassed_level_is_refused():
    level = MeasuredVolume(Series([0, 10], [1.0, 1.4]), VolumeReading.GASSED_LEVEL)
    assert _close(volume=level, density=DENSITY) == Refusal(
        RefusalReason.GASSED_LEVEL, Channel.VOLUME
    )


def test_carbon_dioxide_neither_given_nor_absent_is_partial_over_the_counted_terms():
    result = _value(_close(gas=("oxygen",)))
    assert result.calculated_end_mass_g == pytest.approx(1458.2)
    assert result.closure == pytest.approx(1.039196, abs=SIX_PLACES)
    assert result.net_carbon_dioxide_release_g is None
    assert (result.coverage, result.missing_terms) == (Coverage.PARTIAL, ("carbon_dioxide",))


def test_carbon_dioxide_declared_absent_counts_zero_and_stays_complete():
    result = _value(_close(gas=("oxygen",), absent=("carbon_dioxide",)))
    assert result.net_carbon_dioxide_release_g == 0.0
    assert (result.coverage, result.missing_terms) == (Coverage.COMPLETE, ())


def test_a_sampled_channel_is_weighed_at_the_density_through_the_interval():
    density = DensitySeries(Series([0, 10], [1000.0, 1060.0]))
    scale = WeightOverDensity(SCALE.broth_mass_g, density)
    channel = Series([0, 10], [0.0, 0.06])
    result = _value(_close(volume=scale, withdrawals=None, sampled=channel))
    assert result.sampled_g == pytest.approx(61.8)
    assert result.closure == pytest.approx(1.0)
    assert result.withdrawal_source is WithdrawalSource.CHANNEL


def test_sampling_refuses_the_first_repeated_time_even_outside_the_window():
    channel = Series([-1, -1, 0, 5, 5, 10], [0.0, 0.0, 0.0, 0.03, 0.03, 0.06])
    assert _close(withdrawals=None, sampled=channel) == Refusal(
        RefusalReason.REPEATED_TIME, Channel.SAMPLED_VOLUME, None, -1
    )


def test_no_sampling_counts_zero_and_does_not_make_the_result_partial():
    result = _value(_close(withdrawals=None))
    assert result.unaccounted_g == pytest.approx(61.8)
    assert result.withdrawal_source is WithdrawalSource.NOT_SUPPLIED
    assert result.coverage is Coverage.COMPLETE


def test_a_falling_feed_total_is_refused():
    result = _close(feed_g=-5.0)
    assert result == Refusal(RefusalReason.DECREASING_COUNTER, Channel.DELIVERED, "feed", 0)


@pytest.mark.reference
@pytest.mark.parametrize(
    ("times", "grams", "falls_from"),
    [
        pytest.param([0, 10], [30.0, 5.0], 0, id="reset"),
        pytest.param([0, 5, 10], [30.0, 10.0, 35.0], 0, id="dip-that-recovers"),
        pytest.param([0, 5, 10], [0.0, 30.0, 10.0], 5, id="late-reset-above-the-start"),
    ],
)
def test_a_falling_evaporation_total_is_refused(times, grams, falls_from):
    assert _close(evaporation=Series(times, grams)) == Refusal(
        RefusalReason.DECREASING_COUNTER, Channel.REMOVED, None, falls_from
    )


@pytest.mark.reference
@pytest.mark.parametrize(
    ("evaporation", "removed_g", "closure"),
    [
        pytest.param(_ramp(30.0, 30.0), 0.0, 1423.2 / 1403.2, id="flat"),
        pytest.param(Series([0, 5, 10], [30.0, 30.0, 50.0]), 20.0, 1.0, id="flat-then-rising"),
        pytest.param(Series([-5, 0, 10], [40.0, 0.0, 20.0]), 20.0, 1.0, id="reset-before-start"),
        pytest.param(2.0, 20.0, 1.0, id="rate"),
    ],
)
def test_evaporation_that_never_falls_in_the_window_is_counted(evaporation, removed_g, closure):
    result = _value(_close(evaporation=evaporation))
    assert result.removed_g == pytest.approx(removed_g)
    assert result.closure == pytest.approx(closure)
    assert result.coverage is Coverage.COMPLETE


@pytest.mark.reference
def test_net_gas_exchange_may_fall():
    result = _value(_close(uptake_g=-40.0, release_g=-55.0))
    assert result.calculated_end_mass_g == pytest.approx(1433.2)
    assert result.coverage is Coverage.COMPLETE
