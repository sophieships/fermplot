"""Gas totals from a controller's rates and totals, and the three forms on one run.

Every expected value is worked out by hand. Units are mol/h, mol/(L·h), g, L and h.
"""

import pytest

from app.core.composition import FormulaKind, molar_mass, read_formula
from app.services.reactor_balance import Channel, Refusal, RefusalReason
from app.services.reactor_gas import (
    GasForm,
    GasTotals,
    NegativeSpan,
    gas_totals_from_composition,
    gas_totals_from_rates,
    gas_totals_from_totals,
    respiratory_quotient,
)
from app.services.reactor_gas_record import (
    ControllerRate,
    ControllerTotal,
    FlowSource,
    GasBasis,
    InletLine,
    Outlet,
    Sign,
)
from app.services.reactor_record import Series

OXYGEN_G_PER_MOL = molar_mass(read_formula("O2", FormulaKind.MOLECULAR))
CARBON_DIOXIDE_G_PER_MOL = molar_mass(read_formula("CO2", FormulaKind.MOLECULAR))
HOURS = (0, 1, 2, 3, 4)


def flat(value, times=(0, 10)):
    return Series(times, [value] * len(times))


def vessel(rate, sign=Sign.AS_NAMED):
    return ControllerRate(rate, sign, None)


def value(result, kind=GasTotals):
    assert isinstance(result, kind), result
    return result


def from_rates(oxygen_uptake, carbon_dioxide_release, gap=10):
    return value(
        gas_totals_from_rates(oxygen_uptake, carbon_dioxide_release, max_bracket_gap_hours=gap)
    )


@pytest.mark.core
def test_negative_net_uptake_is_reported_with_its_span_and_never_clipped():
    oxygen = vessel(Series(HOURS, [0.01, 0.01, -0.01, -0.01, 0.01]))
    result = from_rates(oxygen, vessel(flat(0.01, HOURS)), gap=1)
    assert result.net_oxygen_uptake_g.values == pytest.approx(
        [moles * OXYGEN_G_PER_MOL for moles in (0, 0.01, 0.01, 0, 0)], abs=1e-15
    )
    (span,) = result.oxygen_given_back
    assert (span.start_hours, span.end_hours) == (2, 3)
    assert span.amount_g == pytest.approx(0.01 * OXYGEN_G_PER_MOL, rel=1e-12)
    assert result.carbon_dioxide_taken_up == ()
    assert respiratory_quotient(result, 0, 4, max_bracket_gap_hours=1) == Refusal(
        RefusalReason.NON_POSITIVE_CONSUMPTION, species="oxygen"
    )


def test_a_controller_rate_is_multiplied_back_by_the_volume_it_was_divided_by():
    per_litre = ControllerRate(flat(0.005), Sign.AS_NAMED, 2.0)
    result = from_rates(per_litre, vessel(flat(0.01)))
    assert (result.form, result.outlet_flow_method, result.inert_gas, result.setpoint_lines) == (
        GasForm.RATES,
        None,
        None,
        (),
    )
    assert result.net_oxygen_uptake_g.values[-1] == pytest.approx(0.1 * OXYGEN_G_PER_MOL)
    assert result.net_carbon_dioxide_release_g.values[-1] == pytest.approx(
        0.1 * CARBON_DIOXIDE_G_PER_MOL
    )
    reversed_rate = ControllerRate(flat(-0.005), Sign.REVERSED, 2.0)
    reversed_result = from_rates(reversed_rate, vessel(flat(0.01)))
    assert reversed_result.net_oxygen_uptake_g.values[-1] == pytest.approx(0.1 * OXYGEN_G_PER_MOL)
    rising = ControllerRate(flat(0.01), Sign.AS_NAMED, Series([0, 10], [1.0, 2.0]))
    assert from_rates(rising, vessel(flat(0.01))).net_oxygen_uptake_g.values[-1] == (
        pytest.approx(0.15 * OXYGEN_G_PER_MOL)
    )


def test_a_rate_volume_at_or_below_zero_is_refused_at_the_time_it_is_read():
    for volume, time in ((0.0, 0), (Series([0, 10], [1.0, -1.0]), 10)):
        carbon_dioxide = ControllerRate(flat(0.005), Sign.AS_NAMED, volume)
        assert gas_totals_from_rates(
            vessel(flat(0.01)), carbon_dioxide, max_bracket_gap_hours=10
        ) == Refusal(RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, "carbon_dioxide", time)


def test_controller_totals_come_back_as_they_are_with_their_spans():
    oxygen = Series(HOURS, [0, 1, 3, 2, 4])
    carbon_dioxide = Series([0, 4], [0.0, 2.0])
    for sign, reported in (
        (Sign.AS_NAMED, oxygen),
        (Sign.REVERSED, Series(HOURS, [0, -1, -3, -2, -4])),
    ):
        result = value(
            gas_totals_from_totals(
                ControllerTotal(reported, sign), ControllerTotal(carbon_dioxide, Sign.AS_NAMED)
            )
        )
        assert (result.form, result.outlet_flow_method) == (GasForm.TOTALS, None)
        assert result.net_oxygen_uptake_g == oxygen
        assert result.net_carbon_dioxide_release_g == carbon_dioxide
        assert result.oxygen_given_back == (NegativeSpan(2, 3, 1),)
    repeated = ControllerTotal(Series([0, 1, 1], [0.0, 1.0, 2.0]), Sign.AS_NAMED)
    assert gas_totals_from_totals(ControllerTotal(oxygen, Sign.AS_NAMED), repeated) == Refusal(
        RefusalReason.REPEATED_TIME, Channel.REMOVED, "carbon_dioxide", 1
    )


@pytest.mark.core
def test_the_three_forms_give_the_same_totals_for_one_run():
    times = (0, 5, 10)
    air = Series(times, [1.0, 1.5, 2.0])
    composition = value(
        gas_totals_from_composition(
            [
                InletLine(
                    "air",
                    air,
                    FlowSource.MEASURED,
                    GasBasis.DRY,
                    GasBasis.DRY,
                    0.2095,
                    0.0004,
                    None,
                    None,
                )
            ],
            Outlet(
                GasBasis.DRY, flat(0.1949, times), flat(0.0150, times), None, None, None, None, None
            ),
            max_bracket_gap_hours=5,
        )
    )
    rates = from_rates(
        vessel(Series(times, [0.0146 * flow for flow in air.values])),
        ControllerRate(Series(times, [-0.0073 * flow for flow in air.values]), Sign.REVERSED, 2.0),
        gap=5,
    )
    moles = [0.0146 * air_moles for air_moles in (0, 6.25, 15)]
    reported = value(
        gas_totals_from_totals(
            ControllerTotal(Series(times, [n * OXYGEN_G_PER_MOL for n in moles]), Sign.AS_NAMED),
            ControllerTotal(
                Series(times, [n * CARBON_DIOXIDE_G_PER_MOL for n in moles]), Sign.AS_NAMED
            ),
        )
    )
    for result in (composition, rates, reported):
        assert result.net_oxygen_uptake_g.times_hours == times
        assert result.net_oxygen_uptake_g.values == pytest.approx(
            reported.net_oxygen_uptake_g.values, rel=1e-9
        )
        assert result.net_carbon_dioxide_release_g.values == pytest.approx(
            reported.net_carbon_dioxide_release_g.values, rel=1e-9
        )
        quotient = respiratory_quotient(result, 0, 10, max_bracket_gap_hours=5)
        assert quotient == pytest.approx(1, rel=1e-9)


def test_a_quotient_is_read_under_the_gap_cap_inside_the_totals():
    result = from_rates(vessel(flat(0.02)), vessel(flat(0.01)))
    assert respiratory_quotient(result, 2, 8, max_bracket_gap_hours=10) == pytest.approx(0.5)
    assert respiratory_quotient(result, 2, 8, max_bracket_gap_hours=5) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE,
        Channel.DELIVERED,
        "oxygen",
        segment_start_hours=0,
        segment_end_hours=10,
    )
    assert respiratory_quotient(result, 2, 12, max_bracket_gap_hours=10) == Refusal(
        RefusalReason.NO_ONLINE_BRACKET, Channel.DELIVERED, "oxygen", 12
    )
    with pytest.raises(ValueError, match="start_hours.*after end_hours"):
        respiratory_quotient(result, 8, 2, max_bracket_gap_hours=10)
