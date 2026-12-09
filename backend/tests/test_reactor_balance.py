"""Reactor balance on hand-built runs whose answers are derived in closed form below.

Every expected value is written out from the run's definition, never read back from the
module. Units are g, L and h throughout.
"""

import math

import pytest

from app.services.balance.kernel.balance import (
    corrected_log_amounts,
    species_balance,
    species_yield,
)
from app.services.balance.kernel.balance_results import SpeciesBalance, SpeciesYield
from app.services.balance.kernel.record import MeasuredVolume, ReactorRecord, Series, VolumeReading
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason

GAP = 1.0
HOURS = [float(t) for t in range(11)]


def _series(times, f):
    return Series(list(times), [f(t) for t in times])


def _measured(series):
    return MeasuredVolume(series, VolumeReading.UNGASSED_VOLUME)


def _record(volume=lambda t: 2.0, concentrations=None, sampled=None, delivered=None, online=HOURS):
    return ReactorRecord(
        volume=None if volume is None else _measured(_series(online, volume)),
        concentrations_g_per_l=concentrations or {},
        sampled_volume_l=None if sampled is None else _series(online, sampled),
        delivered_g={k: _series(online, f) for k, f in (delivered or {}).items()},
    )


def _yield(record, start=0, end=10, gap=GAP):
    return species_yield(
        record,
        formed="x",
        consumed="s",
        start_hours=start,
        end_hours=end,
        max_bracket_gap_hours=gap,
    )


def _value(result, kind):
    assert isinstance(result, kind), result
    return result


def test_batch_yield_at_constant_volume_is_the_concentration_ratio():
    record = _record(
        concentrations={
            "x": _series([0, 5, 10], lambda t: 0.5 + 0.5 * t),
            "s": _series([0, 5, 10], lambda t: 20 - t),
        }
    )
    result = _value(_yield(record), SpeciesYield)
    assert result.value_g_per_g == pytest.approx((5.5 - 0.5) / (20 - 10), rel=1e-12)
    assert result.consumed.net_formation_g == pytest.approx(-(20 - 10) * 2.0, rel=1e-12)


def test_fed_batch_yield_counts_the_delivered_substrate():
    record = _record(
        volume=lambda t: 1 + t / 10,
        delivered={"s": lambda t: 10 * t},
        concentrations={
            "x": _series([0, 10], lambda t: t / 2),
            "s": _series([0, 10], lambda t: 20 - t),
        },
    )
    result = _value(_yield(record), SpeciesYield)
    consumed = 20 * 1 + 100 - 10 * 2
    formed = 5 * 2 - 0 * 1
    assert (consumed, formed) == (100, 10)
    assert result.consumed.delivered_g == pytest.approx(100, rel=1e-12)
    assert result.consumed.net_formation_g == pytest.approx(-consumed, rel=1e-12)
    assert result.formed.net_formation_g == pytest.approx(formed, rel=1e-12)
    assert result.value_g_per_g == pytest.approx(0.1, rel=1e-12)
    assert result.value_g_per_g != pytest.approx((5 - 0) / (20 - 10))


def test_pure_dilution_forms_nothing_and_leaves_the_corrected_amount_flat():
    record = ReactorRecord(
        volume=_measured(Series([0, 5, 10], [1.0, 2.0, 4.0])),
        concentrations_g_per_l={
            "x": Series([0, 5, 10], [8.0, 4.0, 2.0]),
            "s": Series([0, 10], [20.0, (20 + 300) / 4]),
        },
        delivered_g={"s": Series([0, 5, 10], [0.0, 100.0, 300.0])},
    )
    substrate = _value(species_balance(record, "s", 0, 10, max_bracket_gap_hours=5), SpeciesBalance)
    assert (substrate.start_amount_g, substrate.end_amount_g) == (20, 320)
    assert substrate.net_formation_g == pytest.approx(320 - 20 - 300, abs=1e-12)
    corrected = _value(corrected_log_amounts(record, "x", 0, 10, max_bracket_gap_hours=5), Series)
    assert corrected.values == (math.log(8),) * 3


def test_sampling_changes_amounts_but_forms_nothing():
    online = [t / 2 for t in range(21)]
    record = _record(
        online=online,
        volume=lambda t: 2.0 if t < 5 else 1.5,
        sampled=lambda t: 0.0 if t < 5 else 0.5,
        concentrations={"x": _series([0, 5, 10], lambda t: 10.0)},
    )
    balance = _value(species_balance(record, "x", 0, 10, max_bracket_gap_hours=GAP), SpeciesBalance)
    assert (balance.start_amount_g, balance.end_amount_g) == (20, 15)
    assert balance.withdrawn_g == pytest.approx(10 * 0.5, rel=1e-12)
    assert balance.net_formation_g == pytest.approx(0, abs=1e-12)
    corrected = _value(corrected_log_amounts(record, "x", 0, 10, max_bracket_gap_hours=GAP), Series)
    assert corrected.values == pytest.approx([math.log(20)] * 3, rel=1e-12)


def test_a_continuous_bleed_is_integrated_against_the_concentration():
    record = _record(
        volume=lambda t: 1 - 0.1 * t,
        sampled=lambda t: 0.1 * t,
        concentrations={"p": _series([0, 6], lambda t: 2 * t)},
    )
    balance = _value(species_balance(record, "p", 0, 6, max_bracket_gap_hours=GAP), SpeciesBalance)
    formed = 2 * (6 - 0.1 * 6**2 / 2)
    withdrawn = 0.1 * 2 * 6**2 / 2
    assert balance.end_amount_g == pytest.approx(12 * 0.4, rel=1e-12)
    assert balance.withdrawn_g == pytest.approx(withdrawn, rel=1e-12)
    assert balance.net_formation_g == pytest.approx(formed, rel=1e-12)


def test_the_withdrawn_integral_bends_at_every_observation_between_online_readings():
    record = _record(
        online=[0, 2],
        volume=lambda t: 1 - 0.1 * t,
        sampled=lambda t: 0.1 * t,
        concentrations={"p": Series([0, 1, 2], [0.0, 4.0, 4.0])},
    )
    balance = _value(species_balance(record, "p", 0, 2, max_bracket_gap_hours=2), SpeciesBalance)
    assert balance.withdrawn_g == pytest.approx(0.1 * (4 * 1**2 / 2 + 4 * 1), rel=1e-12)
    assert species_balance(record, "p", 0, 2, max_bracket_gap_hours=1) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE,
        Channel.SAMPLED_VOLUME,
        segment_start_hours=0,
        segment_end_hours=2,
    )


def test_the_dilution_integral_bends_at_every_reading_of_either_online_clock():
    dilution = {0: 0.0, 2: 1 / 4 + math.log(2) / 2}
    dilution[4] = dilution[2] + 1 / 2 + math.log(2)
    volume = {0: 1.0, 1: 1.0, 2: 0.5, 3: 0.5, 4: 0.25}
    record = ReactorRecord(
        volume=_measured(Series(list(volume), list(volume.values()))),
        concentrations_g_per_l={
            "x": Series([0, 2, 4], [math.exp(0.1 * t - dilution[t]) / volume[t] for t in (0, 2, 4)])
        },
        sampled_volume_l=Series([0, 2, 4], [0.0, 0.5, 1.0]),
    )
    corrected = _value(corrected_log_amounts(record, "x", 0, 4, max_bracket_gap_hours=2), Series)
    assert corrected.times_hours == (0, 2, 4)
    assert corrected.values == pytest.approx([0, 0.2, 0.4], abs=1e-12)
    assert corrected_log_amounts(record, "x", 0, 4, max_bracket_gap_hours=1) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE,
        Channel.SAMPLED_VOLUME,
        segment_start_hours=0,
        segment_end_hours=2,
    )


def test_bounds_are_the_observations_inside_the_request():
    record = _record(concentrations={"x": _series(HOURS, lambda t: 1 + t)})
    balance = _value(
        species_balance(record, "x", 0.5, 9.5, max_bracket_gap_hours=GAP), SpeciesBalance
    )
    assert (balance.start_hours, balance.end_hours) == (1, 9)
    assert (balance.start_amount_g, balance.end_amount_g) == (2 * 2, 10 * 2)


def test_an_offline_sample_takes_volume_and_delivered_mass_between_its_bracket():
    record = ReactorRecord(
        volume=_measured(Series([0, 2, 3, 10], [1.0, 1.0, 2.0, 2.0])),
        concentrations_g_per_l={"s": Series([2.5, 10], [4.0, 4.0])},
        delivered_g={"s": Series([0, 2, 3, 10], [0.0, 0.0, 6.0, 6.0])},
    )
    balance = _value(species_balance(record, "s", 0, 10, max_bracket_gap_hours=GAP), SpeciesBalance)
    assert balance.start_amount_g == 4 * 1.5
    assert balance.delivered_g == 6 - 3


def test_disjoint_observation_spans_give_no_yield():
    record = _record(
        online=[float(t) for t in range(12)],
        concentrations={
            "x": _series([0, 1], lambda t: 1 + t),
            "s": _series([10, 11], lambda t: 30 - t),
        },
    )
    assert _yield(record, 0, 11) == Refusal(RefusalReason.NO_SHARED_INTERVAL)


def test_a_yield_uses_only_the_times_both_species_were_observed():
    record = _record(
        concentrations={
            "x": _series([0, 2, 4, 6, 8], lambda t: 1 + t),
            "s": _series([1, 2, 5, 8, 10], lambda t: 20 - t),
        }
    )
    result = _value(_yield(record), SpeciesYield)
    assert (result.formed.start_hours, result.formed.end_hours) == (2, 8)
    assert (result.consumed.start_hours, result.consumed.end_hours) == (2, 8)
    assert result.value_g_per_g == pytest.approx((9 - 3) / (18 - 12), rel=1e-12)


def test_no_volume_channel_is_refused_and_constant_volume_is_never_assumed():
    concentrations = {"x": _series(HOURS, lambda t: 1 + t)}
    for record in (
        _record(volume=None, concentrations=concentrations),
        ReactorRecord(volume=_measured(Series([], [])), concentrations_g_per_l=concentrations),
    ):
        assert species_balance(record, "x", 0, 10, max_bracket_gap_hours=GAP) == Refusal(
            RefusalReason.NO_VOLUME_CHANNEL
        )


def test_an_observation_outside_the_online_record_has_no_bracket():
    record = _record(concentrations={"x": _series([0, 10.5], lambda t: 1.0)})
    assert species_balance(record, "x", 0, 11, max_bracket_gap_hours=GAP) == Refusal(
        RefusalReason.NO_ONLINE_BRACKET, Channel.VOLUME, None, 10.5
    )
    fed = ReactorRecord(
        volume=_measured(_series(HOURS, lambda t: 2.0)),
        concentrations_g_per_l={"s": _series([0, 10], lambda t: 1.0)},
        delivered_g={"s": _series(HOURS[1:], lambda t: t)},
    )
    assert species_balance(fed, "s", 0, 10, max_bracket_gap_hours=GAP) == Refusal(
        RefusalReason.NO_ONLINE_BRACKET, Channel.DELIVERED, "s", 0
    )


def test_a_bracket_wider_than_the_declared_gap_is_refused():
    record = _record(online=[0, 10], concentrations={"x": _series([0, 5, 10], lambda t: 1.0)})
    assert corrected_log_amounts(record, "x", 0, 10, max_bracket_gap_hours=GAP) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE, Channel.VOLUME, segment_start_hours=0, segment_end_hours=10
    )
    wide = corrected_log_amounts(record, "x", 0, 10, max_bracket_gap_hours=10)
    assert _value(wide, Series).values == (math.log(2),) * 3


QUARTERS = [2 + t / 4 for t in range(17)]


def _tracer(sampled_times):
    return ReactorRecord(
        volume=_measured(
            _series(QUARTERS, lambda t: 1 + 0.125 * (t - 2 if t < 4 else t - 4 if t < 6 else 0))
        ),
        concentrations_g_per_l={"tracer": Series([2, 4, 6], [10.0, 8.0, 6.4])},
        sampled_volume_l=_series(sampled_times, lambda t: 0.25 * ((t >= 4) + (t >= 6))),
    )


def test_a_counter_logged_only_at_sample_times_is_a_gap_the_withdrawn_integral_spans():
    sparse = species_balance(_tracer([2, 4, 6]), "tracer", 2, 6, max_bracket_gap_hours=0.5)
    assert sparse == Refusal(
        RefusalReason.BRACKET_TOO_WIDE,
        Channel.SAMPLED_VOLUME,
        segment_start_hours=2,
        segment_end_hours=4,
    )
    dense = _value(
        species_balance(_tracer(QUARTERS), "tracer", 2, 6, max_bracket_gap_hours=0.5),
        SpeciesBalance,
    )
    withdrawn = 0.25 * (8.25 + 8) / 2 + 0.25 * (6.6 + 6.4) / 2
    assert (dense.start_amount_g, dense.end_amount_g) == (10, 6.4)
    assert dense.withdrawn_g == pytest.approx(withdrawn, rel=1e-12)
    assert dense.net_formation_g == pytest.approx(6.4 - 10 + withdrawn, rel=1e-12)


def test_the_growth_correction_caps_every_volume_segment_it_integrates_across():
    record = ReactorRecord(
        volume=_measured(Series([0, 1, 2, 4], [1.0, 1.0, 1.0, 1.0])),
        concentrations_g_per_l={"x": Series([0, 1, 2, 4], [1.0, 2.0, 4.0, 8.0])},
        sampled_volume_l=Series([0, 1, 2, 3, 4], [0.0] * 5),
    )
    assert corrected_log_amounts(record, "x", 0, 4, max_bracket_gap_hours=1) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE, Channel.VOLUME, segment_start_hours=2, segment_end_hours=4
    )
    unsampled = ReactorRecord(
        volume=record.volume, concentrations_g_per_l=record.concentrations_g_per_l
    )
    fitted = _value(corrected_log_amounts(unsampled, "x", 0, 4, max_bracket_gap_hours=1), Series)
    assert fitted.values == pytest.approx([math.log(c) for c in (1, 2, 4, 8)], rel=1e-12)


def test_a_delivered_counter_reset_inside_the_interval_is_refused():
    record = _record(
        online=HOURS[:7],
        volume=lambda t: 1.0,
        delivered={"s": lambda t: 2.5 * t if t <= 2 else t - 2},
        concentrations={"s": Series([0, 3, 6], [1.0, 7.0, 10.0])},
    )
    assert species_balance(record, "s", 0, 6, max_bracket_gap_hours=GAP) == Refusal(
        RefusalReason.DECREASING_COUNTER, Channel.DELIVERED, "s", 2
    )
    after = _value(species_balance(record, "s", 3, 6, max_bracket_gap_hours=GAP), SpeciesBalance)
    assert (after.delivered_g, after.net_formation_g) == (4 - 1, 10 - 7 - 3)


def test_a_sampled_volume_that_falls_is_refused_by_every_quantity_that_reads_it():
    record = _record(
        sampled=lambda t: 0.1 * t - (0.2 if t >= 5 else 0),
        concentrations={"x": _series(HOURS, lambda t: 1.0)},
    )
    decreasing = Refusal(RefusalReason.DECREASING_COUNTER, Channel.SAMPLED_VOLUME, None, 4)
    assert species_balance(record, "x", 0, 10, max_bracket_gap_hours=GAP) == decreasing
    assert corrected_log_amounts(record, "x", 0, 10, max_bracket_gap_hours=GAP) == decreasing


def test_a_counter_with_flat_stretches_still_balances():
    record = _record(
        online=HOURS[:7],
        volume=lambda t: 1.0,
        delivered={"s": lambda t: 3.0 * (t >= 2) + 3.0 * (t >= 5)},
        concentrations={"s": Series([0, 6], [1.0, 7.0])},
    )
    balance = _value(species_balance(record, "s", 0, 6, max_bracket_gap_hours=GAP), SpeciesBalance)
    assert (balance.delivered_g, balance.net_formation_g) == (6, 7 - 1 - 6)


def test_too_few_observations_in_the_interval_are_refused():
    record = _record(concentrations={"x": _series([0, 4, 8], lambda t: 1 + t)})
    insufficient = Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, species="x")
    assert species_balance(record, "x", 3, 7, max_bracket_gap_hours=GAP) == insufficient
    assert corrected_log_amounts(record, "x", 0, 4, max_bracket_gap_hours=GAP) == insufficient
    assert species_balance(record, "missing", 0, 10, max_bracket_gap_hours=GAP) == Refusal(
        RefusalReason.INSUFFICIENT_OBSERVATIONS, species="missing"
    )


def test_a_substrate_that_was_not_consumed_gives_no_yield():
    record = _record(
        concentrations={
            "x": _series([0, 10], lambda t: 1 + t),
            "s": _series([0, 10], lambda t: 5.0 + t),
        }
    )
    assert _yield(record) == Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species="s")


def test_non_positive_observations_are_left_out_of_the_log():
    readings = {0: 0.0, 1: math.exp(0.1), 2: -0.5, 3: math.exp(0.3), 4: math.exp(0.4)}
    record = _record(concentrations={"x": Series(list(readings), list(readings.values()))})
    corrected = _value(corrected_log_amounts(record, "x", 0, 4, max_bracket_gap_hours=GAP), Series)
    assert corrected.times_hours == (1, 3, 4)
    assert corrected.values == pytest.approx([t + math.log(2) for t in (0.1, 0.3, 0.4)], rel=1e-12)
    sparse = _record(concentrations={"x": Series([0, 1, 2, 3], [1.0, 0.0, 2.0, 0.0])})
    assert corrected_log_amounts(sparse, "x", 0, 3, max_bracket_gap_hours=GAP) == Refusal(
        RefusalReason.NON_POSITIVE_AMOUNT, species="x"
    )


REPEATED = [0.0, 1.0, 1.0, 2.0]
UNIQUE = [0.0, 1.0, 2.0]
LITRE = _measured(Series(UNIQUE, [1.0] * 3))


@pytest.mark.parametrize(
    ("record", "channel", "species"),
    [
        (
            ReactorRecord(
                volume=_measured(Series(REPEATED, [1.0] * 4)),
                concentrations_g_per_l={"x": Series(UNIQUE, [1.0] * 3)},
            ),
            Channel.VOLUME,
            None,
        ),
        (
            ReactorRecord(volume=LITRE, concentrations_g_per_l={"x": Series(REPEATED, [1.0] * 4)}),
            Channel.CONCENTRATION,
            "x",
        ),
        (
            ReactorRecord(
                volume=LITRE,
                sampled_volume_l=Series(REPEATED, [0.0] * 4),
                concentrations_g_per_l={"x": Series(UNIQUE, [1.0] * 3)},
            ),
            Channel.SAMPLED_VOLUME,
            None,
        ),
        (
            ReactorRecord(
                volume=LITRE,
                delivered_g={"x": Series(REPEATED, [0.0] * 4)},
                concentrations_g_per_l={"x": Series(UNIQUE, [1.0] * 3)},
            ),
            Channel.DELIVERED,
            "x",
        ),
    ],
)
def test_a_repeated_time_is_refused_with_its_channel_and_time(record, channel, species):
    assert species_balance(record, "x", 0, 2, max_bracket_gap_hours=GAP) == Refusal(
        RefusalReason.REPEATED_TIME, channel, species, 1.0
    )


def test_a_working_volume_that_is_not_positive_is_refused():
    record = _record(volume=lambda t: 10.0 - t, concentrations={"x": _series(HOURS, lambda t: 1.0)})
    assert species_balance(record, "x", 0, 10, max_bracket_gap_hours=GAP) == Refusal(
        RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, None, 10
    )
    drained = _value(species_balance(record, "x", 0, 9, max_bracket_gap_hours=GAP), SpeciesBalance)
    assert drained.end_amount_g == 1


def test_malformed_calls_and_series_are_caller_defects():
    record = _record(concentrations={"x": _series(HOURS, lambda t: 1.0)})
    for start, end, gap, reason in (
        (5, 1, GAP, "start_hours.*after end_hours"),
        (math.nan, 1, GAP, "start_hours.*NaN"),
        (0, 1, -1, "max_bracket_gap_hours.*negative"),
        (0, 1, math.nan, "max_bracket_gap_hours.*NaN"),
    ):
        with pytest.raises(ValueError, match=reason):
            species_balance(record, "x", start, end, max_bracket_gap_hours=gap)
    for times, values, reason in (
        ([1, 0], [1, 2], "times.*decrease"),
        ([0], [1, 2], "one value per time"),
        ([0], [True], "reading.*bool"),
        ([0, 1], [1, math.inf], "reading.*finite"),
        ([math.nan, 1], [1, 2], "reading.*finite"),
        ([0, 1], [-math.inf, 2], "reading.*finite"),
    ):
        with pytest.raises(ValueError, match=reason):
            Series(times, values)
