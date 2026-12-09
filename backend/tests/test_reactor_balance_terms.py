"""Balance terms on hand-built runs: removed mass, sample and addition lists, sorts and helpers.

Every expected value is worked out by hand from the run's definition. Units are g, L and h.
"""

import math
from dataclasses import replace

import pytest

from app.services.balance.kernel.balance import (
    corrected_log_amounts,
    species_balance,
    species_balances,
    species_yield,
)
from app.services.balance.kernel.balance_results import SpeciesBalance
from app.services.balance.kernel.record import (
    MeasuredVolume,
    ReactorRecord,
    SampleOrder,
    Series,
    SpeciesSort,
    VolumeReading,
    WithdrawalSource,
)
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.kernel.vessel import cumulative_from_rate, online_value


def _measured(times, litres):
    return MeasuredVolume(Series(times, litres), VolumeReading.UNGASSED_VOLUME)


def _value(result, kind):
    assert isinstance(result, kind), result
    return result


def _balance(record, species, start=0, end=10, gap=10):
    return _value(
        species_balance(record, species, start, end, max_bracket_gap_hours=gap), SpeciesBalance
    )


TWO_LITRES = _measured([0, 5, 10], [2.0, 2.0, 2.0])
FLAT = Series([0, 10], [1.0, 1.0])


@pytest.mark.core
def test_net_formation_of_a_conserved_tracer_is_zero_across_all_five_terms():
    record = ReactorRecord(
        volume=TWO_LITRES,
        concentrations_g_per_l={"tracer": Series([0, 10], [5.0, 5.0])},
        withdrawals=[(4, 0.2)],
        delivered_g={"tracer": [(3, 4.0)]},
        removed_g={"tracer": Series([0, 10], [0.0, 3.0])},
    )
    balance = _balance(record, "tracer")
    assert (balance.start_amount_g, balance.end_amount_g) == (10, 10)
    assert (balance.delivered_g, balance.withdrawn_g, balance.removed_g) == pytest.approx((4, 1, 3))
    assert balance.net_formation_g == pytest.approx(10 - 10 - 4 + 1 + 3, abs=1e-12)


def test_a_conserved_tracer_sampled_as_a_list_forms_nothing():
    record = ReactorRecord(
        volume=_measured([0, 9], [2.0, 1.5]),
        concentrations_g_per_l={"tracer": Series([0, 3, 9], [5.0, 5.0, 5.0])},
        withdrawals=[(6.5, 0.3), (2.5, 0.2)],
    )
    balance = _balance(record, "tracer", end=9, gap=9)
    assert balance.withdrawal_source is WithdrawalSource.SAMPLES
    assert (balance.start_amount_g, balance.end_amount_g) == (10, 7.5)
    assert balance.withdrawn_g == pytest.approx(5 * (0.2 + 0.3), rel=1e-12)
    assert balance.net_formation_g == pytest.approx(0, abs=1e-12)


@pytest.mark.parametrize(
    ("order", "volumes", "start_g", "end_g", "withdrawn_g"),
    [
        (None, [2.0, 1.9, 1.8], 2.0, 9.0, 0.4),
        (SampleOrder.AFTER, [1.9, 1.8, 1.7], 1.9, 8.5, 0.8),
    ],
    ids=["before", "after"],
)
def test_net_formation_counts_samples_between_the_readings(
    order, volumes, start_g, end_g, withdrawn_g
):
    times = [0, 10, 20]
    record = ReactorRecord(
        volume=_measured(times, volumes),
        concentrations_g_per_l={"product": Series(times, [1.0, 3.0, 5.0])},
        withdrawals=[(0, 0.1), (10, 0.1), (20, 0.1)],
    )
    if order is not None:
        record = replace(record, sample_order=order)
    balance = _balance(record, "product", end=20)
    assert (balance.start_amount_g, balance.end_amount_g, balance.withdrawn_g) == pytest.approx(
        (start_g, end_g, withdrawn_g)
    )
    assert balance.net_formation_g == pytest.approx(7.4)


def test_batch_medium_at_the_start_is_part_of_the_measured_opening_amount():
    record = ReactorRecord(
        volume=_measured([0, 10], [2.0, 1.9]),
        concentrations_g_per_l={"glucose": Series([0, 10], [20.0, 5.0])},
        withdrawals=[(0, 0.1)],
        charges_g={"glucose": [(0, 40.0)]},
    )
    balance = _balance(record, "glucose")
    assert (balance.start_amount_g, balance.end_amount_g) == (40, 9.5)
    assert (balance.delivered_g, balance.withdrawn_g) == (0, 2)
    assert balance.net_formation_g == pytest.approx(-28.5)


def test_a_charge_keeps_its_opening_classification_when_the_window_starts_earlier():
    record = ReactorRecord(
        volume=_measured([-2, 10], [2.0, 2.0]),
        concentrations_g_per_l={"tracer": Series([-2, 10], [6.0, 7.5])},
        charges_g={"tracer": [(0, 10.0)]},
    )
    balance = _balance(record, "tracer", start=-2, gap=12)
    assert (balance.start_amount_g, balance.end_amount_g) == (12, 15)
    assert (balance.delivered_g, balance.net_formation_g) == (0, 3)


@pytest.mark.parametrize("order", [SampleOrder.BEFORE, SampleOrder.AFTER])
def test_a_charge_at_the_closing_reading_is_excluded_from_delivered_mass(order):
    record = ReactorRecord(
        volume=TWO_LITRES,
        concentrations_g_per_l={"tracer": Series([0, 10], [1.0, 1.0])},
        charges_g={"tracer": [(10, 10.0)]},
        sample_order=order,
    )
    balance = _balance(record, "tracer", gap=5)
    assert (balance.delivered_g, balance.net_formation_g) == (0, 0)


def test_the_balance_says_how_sampling_was_counted():
    base = ReactorRecord(volume=TWO_LITRES, concentrations_g_per_l={"x": FLAT})
    for source, record in (
        (
            WithdrawalSource.CHANNEL,
            replace(base, sampled_volume_l=Series([0, 10], [0.0, 0.0])),
        ),
        (WithdrawalSource.SAMPLES, replace(base, withdrawals=[])),
        (WithdrawalSource.NOT_SUPPLIED, base),
    ):
        balance = _balance(record, "x")
        assert (balance.withdrawal_source, balance.withdrawn_g) == (source, 0)


def test_a_stripped_product_forms_what_the_vessel_holds_plus_what_left_in_the_gas():
    record = ReactorRecord(
        volume=TWO_LITRES,
        concentrations_g_per_l={"ethanol": Series([0, 10], [0.0, 10.0])},
        removed_g={"ethanol": Series([0, 5, 10], [0.0, 1.5, 4.0])},
    )
    balance = _balance(record, "ethanol", gap=5)
    assert (balance.end_amount_g - balance.start_amount_g, balance.removed_g) == (20, 4)
    assert balance.net_formation_g == pytest.approx(20 + 4, rel=1e-12)


def test_species_share_the_times_inside_the_request_at_which_all_were_observed():
    record = ReactorRecord(
        volume=TWO_LITRES,
        concentrations_g_per_l={
            "x": Series([0, 2, 4, 6, 8], [1.0, 3.0, 5.0, 7.0, 9.0]),
            "s": Series([1, 2, 5, 8, 10], [20.0, 19.0, 16.0, 13.0, 11.0]),
            "p": Series([2, 3, 6, 8, 9], [0.0, 0.5, 2.0, 3.0, 3.5]),
        },
    )
    balances = species_balances(record, ["x", "s", "p"], 0, 10, max_bracket_gap_hours=10)
    assert {name: (b.start_hours, b.end_hours) for name, b in balances.items()} == {
        "x": (2, 8),
        "s": (2, 8),
        "p": (2, 8),
    }
    assert balances["s"].net_formation_g == pytest.approx((13 - 19) * 2, rel=1e-12)
    late = species_balances(record, ["x", "s", "p"], 3, 10, max_bracket_gap_hours=10)
    assert late == Refusal(RefusalReason.NO_SHARED_INTERVAL)


@pytest.mark.parametrize("observed", [[0, 10], [0, 2, 4, 10], [0, 2.99, 3.01, 10]])
def test_a_bolus_between_two_observations_is_counted_in_full(observed):
    record = ReactorRecord(
        volume=TWO_LITRES,
        concentrations_g_per_l={"s": Series(observed, [1.0] * len(observed))},
        delivered_g={"s": [(3, 5.0)]},
    )
    balance = _balance(record, "s", gap=0.5)
    assert (balance.delivered_g, balance.net_formation_g) == (5, -5)


@pytest.mark.parametrize(("order", "delivered"), [(SampleOrder.BEFORE, 2), (SampleOrder.AFTER, 3)])
def test_listed_additions_follow_the_order_of_the_readings(order, delivered):
    record = ReactorRecord(
        volume=TWO_LITRES,
        concentrations_g_per_l={"s": FLAT},
        delivered_g={"s": [(0, 2.0), (10, 3.0)]},
        sample_order=order,
    )
    assert _balance(record, "s").delivered_g == delivered


def test_an_unassayed_species_separates_opening_charges_and_deliveries():
    record = ReactorRecord(
        volume=_measured([-2, 6], [2.0, 2.0]),
        concentrations_g_per_l={"x": Series([-2, 6], [1.0, 2.0])},
        charges_g={"extract": [(-2, 4.0), (-3, 6.0), (0, 7.0)]},
        delivered_g={"extract": [(-3, 1.0), (-2, 3.0), (4, 2.0), (6, 1.0), (8, 1.0)]},
        sorts={"extract": SpeciesSort.UNASSAYED},
    )
    balances = species_balances(record, ["x", "extract"], -2, 10, max_bracket_gap_hours=10)
    extract = balances["extract"]
    assert (extract.start_hours, extract.end_hours) == (-2, 6)
    assert (extract.start_amount_g, extract.delivered_g) == (18, 5)
    assert (extract.end_amount_g, extract.withdrawn_g, extract.net_formation_g) == (
        None,
        None,
        None,
    )
    assert species_yield(
        record,
        formed="x",
        consumed="extract",
        start_hours=-2,
        end_hours=10,
        max_bracket_gap_hours=10,
    ) == Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, species="extract")


def test_an_unassayed_feed_that_fell_before_the_interval_is_refused():
    record = ReactorRecord(
        volume=TWO_LITRES,
        concentrations_g_per_l={"x": Series([1, 6], [1.0, 2.0])},
        delivered_g={"extract": Series([0, 0.5, 1, 6], [10.0, 9.0, 9.0, 11.0])},
        sorts={"extract": SpeciesSort.UNASSAYED},
    )
    assert species_balances(record, ["x", "extract"], 0, 10, max_bracket_gap_hours=10) == Refusal(
        RefusalReason.DECREASING_COUNTER, Channel.DELIVERED, "extract", 0
    )


def test_a_declared_species_alone_has_no_interval():
    record = ReactorRecord(
        volume=TWO_LITRES,
        concentrations_g_per_l={},
        delivered_g={"oxygen": Series([0, 10], [0.0, 5.0])},
        sorts={"oxygen": SpeciesSort.FLOW_ONLY},
    )
    assert _value(species_balance(record, "oxygen", 0, 10, max_bracket_gap_hours=10), Refusal) == (
        Refusal(RefusalReason.NO_SHARED_INTERVAL)
    )


NET_UPTAKE = Series([0, 5, 10], [0.0, 32.0, 16.0])


def test_a_flow_only_species_reads_its_net_exchange_as_it_falls():
    record = ReactorRecord(
        volume=TWO_LITRES,
        concentrations_g_per_l={"x": Series([5, 10], [1.0, 2.0])},
        delivered_g={"oxygen": NET_UPTAKE},
        sorts={"oxygen": SpeciesSort.FLOW_ONLY},
    )
    balances = species_balances(record, ["x", "oxygen"], 0, 10, max_bracket_gap_hours=5)
    oxygen = balances["oxygen"]
    assert (oxygen.start_hours, oxygen.end_hours, oxygen.delivered_g) == (5, 10, -16)
    assert (oxygen.start_amount_g, oxygen.end_amount_g, oxygen.withdrawn_g) == (0, 0, 0)
    assert oxygen.net_formation_g == 16


def test_a_removed_series_falls_freely_and_a_delivered_one_with_a_concentration_does_not():
    concentrations = {"x": Series([5, 10], [1.0, 2.0])}
    stripped = ReactorRecord(
        volume=TWO_LITRES, concentrations_g_per_l=concentrations, removed_g={"x": NET_UPTAKE}
    )
    assert _balance(stripped, "x", gap=5).removed_g == -16
    bottle = ReactorRecord(
        volume=TWO_LITRES, concentrations_g_per_l=concentrations, delivered_g={"x": NET_UPTAKE}
    )
    assert species_balance(bottle, "x", 0, 10, max_bracket_gap_hours=5) == Refusal(
        RefusalReason.DECREASING_COUNTER, Channel.DELIVERED, "x", 5
    )


def test_a_listed_amount_below_zero_falls_unless_the_species_is_flow_only():
    record = ReactorRecord(volume=TWO_LITRES, concentrations_g_per_l={"x": FLAT})
    returned = replace(record, delivered_g={"x": [(6, -1.0)]})
    assert species_balance(returned, "x", 0, 10, max_bracket_gap_hours=10) == Refusal(
        RefusalReason.DECREASING_COUNTER, Channel.DELIVERED, "x", 6
    )
    negative = replace(record, withdrawals=[(2, 0.1), (5, -0.1)])
    assert species_balance(negative, "x", 0, 10, max_bracket_gap_hours=10) == Refusal(
        RefusalReason.DECREASING_COUNTER, Channel.SAMPLED_VOLUME, None, 5
    )
    vented = replace(
        record,
        delivered_g={"oxygen": [(4, 3.0), (6, -1.0)]},
        sorts={"oxygen": SpeciesSort.FLOW_ONLY},
    )
    balances = species_balances(vented, ["x", "oxygen"], 0, 10, max_bracket_gap_hours=10)
    assert balances["oxygen"].delivered_g == 2


def test_growth_adds_each_listed_draw_correction_in_the_window():
    concentrations = {"x": Series([0, 1, 2, 3], [1.0, 2.0, 4.0, 8.0])}
    record = ReactorRecord(
        volume=_measured([0, 1, 2, 3], [2.0] * 4),
        concentrations_g_per_l=concentrations,
        withdrawals=[(0, 0.2), (1.5, 0.2), (3, 0.3)],
    )
    corrected = _value(corrected_log_amounts(record, "x", 0, 3, max_bracket_gap_hours=1), Series)
    expected = [
        math.log(2),
        math.log(4) + 0.1053605156578263,
        math.log(8) + 0.2107210313156526,
        math.log(16) + 0.2107210313156526,
    ]
    assert corrected.values == pytest.approx(expected, rel=1e-12)
    sparse = ReactorRecord(
        volume=_measured([0, 3], [2.0, 2.0]),
        concentrations_g_per_l=concentrations,
        withdrawals=[(1.5, 0.2)],
    )
    assert corrected_log_amounts(sparse, "x", 0, 3, max_bracket_gap_hours=1) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE, Channel.VOLUME, segment_start_hours=0, segment_end_hours=3
    )


@pytest.mark.parametrize(("litres", "expected"), [(0.05, 0.051293), (0.20, 0.223144)])
@pytest.mark.parametrize(
    ("order", "first_after"), [(SampleOrder.BEFORE, 2), (SampleOrder.AFTER, 1)]
)
def test_a_listed_draw_matches_a_counter_step_with_the_same_volume_drop(
    litres, expected, order, first_after
):
    times = [0, 1, 2]
    counter = [0.0] * first_after + [litres] * (len(times) - first_after)
    record = ReactorRecord(
        volume=_measured(times, [1.0 - sampled for sampled in counter]),
        concentrations_g_per_l={"x": Series(times, [1.0, 1.0, 1.0])},
        sample_order=order,
    )
    listed = replace(record, withdrawals=[(1, litres)])
    counted = replace(record, sampled_volume_l=Series(times, counter))
    result = _value(corrected_log_amounts(listed, "x", 0, 2, max_bracket_gap_hours=1), Series)
    counter_result = _value(
        corrected_log_amounts(counted, "x", 0, 2, max_bracket_gap_hours=1), Series
    )
    assert result.values[first_after] - math.log(1.0 - litres) == pytest.approx(expected, abs=1e-6)
    assert result.values == pytest.approx(counter_result.values, abs=1e-12)


def test_coincident_draws_share_the_volume_before_the_withdrawals():
    record = ReactorRecord(
        volume=_measured([0, 1, 2], [1.0, 0.7, 0.7]),
        concentrations_g_per_l={"x": Series([0, 1, 2], [1.0, 1.0, 1.0])},
        withdrawals=[(1, 0.05), (1, 0.20)],
        harvested=[(1, 0.05)],
        sample_order=SampleOrder.AFTER,
    )
    corrected = _value(corrected_log_amounts(record, "x", 0, 2, max_bracket_gap_hours=1), Series)
    assert corrected.values == pytest.approx([0.0, 0.0, 0.0], abs=1e-12)
    (warning,) = _balance(record, "x", end=2, gap=1).sample_share_warnings
    assert (warning.time_hours, warning.share) == pytest.approx((1.0, 0.20))


@pytest.mark.parametrize("litres", [1.0, 1.1])
def test_growth_refuses_a_draw_that_leaves_no_volume(litres):
    record = ReactorRecord(
        volume=_measured([0, 1, 2], [1.0, 1.0, 1.0]),
        concentrations_g_per_l={"x": Series([0, 1, 2], [1.0, 2.0, 4.0])},
        withdrawals=[(1, litres)],
    )
    assert corrected_log_amounts(record, "x", 0, 2, max_bracket_gap_hours=1) == Refusal(
        RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, time_hours=1
    )


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"sampled_volume_l": Series([0, 10], [0.0, 0.1]), "withdrawals": [(5, 0.1)]}, "sampling"),
        ({"liquid_fractions": {"y": Series([0, 10], [0.9, 0.9])}}, "liquid fraction"),
        ({"sorts": {"x": SpeciesSort.FLOW_ONLY}}, "no concentration.*flow-only"),
        ({"sorts": {"y": "measured"}}, "measured.*SpeciesSort"),
        ({"withdrawals": [(5, math.nan)]}, "pair.*finite"),
        ({"delivered_g": {"x": [(math.inf, 1.0)]}}, "pair.*finite"),
    ],
)
def test_contradictory_or_malformed_records_cannot_be_built(fields, reason):
    with pytest.raises(ValueError, match=reason):
        ReactorRecord(volume=TWO_LITRES, concentrations_g_per_l={"x": FLAT}, **fields)


def test_an_online_series_is_read_under_the_gap_cap_with_the_channel_given():
    series = Series([0, 2, 3], [1.0, 3.0, 3.0])
    read = {"channel": Channel.REMOVED, "species": "co2"}
    assert online_value(series, 1, max_bracket_gap_hours=2, **read) == pytest.approx(2)
    assert online_value(series, 3, max_bracket_gap_hours=0, **read) == 3
    assert online_value(series, 1, max_bracket_gap_hours=1, **read) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE,
        Channel.REMOVED,
        "co2",
        segment_start_hours=0,
        segment_end_hours=2,
    )
    assert online_value(series, 4, max_bracket_gap_hours=2, **read) == Refusal(
        RefusalReason.NO_ONLINE_BRACKET, Channel.REMOVED, "co2", 4
    )
    repeated = Series([0, 1, 1], [0.0, 1.0, 2.0])
    assert online_value(repeated, 0, max_bracket_gap_hours=2, **read) == Refusal(
        RefusalReason.REPEATED_TIME, Channel.REMOVED, "co2", 1
    )
    with pytest.raises(ValueError, match="time_hours.*NaN"):
        online_value(series, math.nan, max_bracket_gap_hours=2, **read)


def test_a_rate_is_summed_into_a_cumulative_series_on_its_own_times():
    rate = Series([0, 1, 3], [2.0, 4.0, 4.0])
    read = {"channel": Channel.DELIVERED, "species": "oxygen"}
    cumulative = _value(cumulative_from_rate(rate, max_bracket_gap_hours=2, **read), Series)
    assert cumulative.times_hours == (0, 1, 3)
    assert cumulative.values == pytest.approx([0, (2 + 4) / 2, 3 + 4 * 2], rel=1e-12)
    assert cumulative_from_rate(rate, max_bracket_gap_hours=1, **read) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE,
        Channel.DELIVERED,
        "oxygen",
        segment_start_hours=1,
        segment_end_hours=3,
    )
    repeated = Series([0, 1, 1], [2.0, 4.0, 4.0])
    assert cumulative_from_rate(repeated, max_bracket_gap_hours=2, **read) == Refusal(
        RefusalReason.REPEATED_TIME, Channel.DELIVERED, "oxygen", 1
    )
    with pytest.raises(ValueError, match="max_bracket_gap_hours.*negative"):
        cumulative_from_rate(rate, max_bracket_gap_hours=-1, **read)
