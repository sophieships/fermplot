"""Gas totals from off-gas composition on hand-built runs: bases, outlet flow and inlet lines.

The wet outlet is the check of the example in the gas-basis derivations: a dry air inlet
of 1 mol/h, and an outlet with 3 % water. Units are mol/h, g and h.
"""

import pytest

from app.core.composition import FormulaKind, molar_mass, read_formula
from app.services.balance.kernel import (
    Channel,
    FlowSource,
    GasBasis,
    GasForm,
    GasFractionRefusal,
    GasTotals,
    InertGas,
    InletLine,
    Outlet,
    OutletFlowMethod,
    Refusal,
    RefusalReason,
    Series,
    gas_totals_from_composition,
    respiratory_quotient,
)

DRY, WET = GasBasis.DRY, GasBasis.WET
OXYGEN_G_PER_MOL = molar_mass(read_formula("O2", FormulaKind.MOLECULAR))
CARBON_DIOXIDE_G_PER_MOL = molar_mass(read_formula("CO2", FormulaKind.MOLECULAR))
WET_NITROGEN = 0.97 * 0.7808 * 0.791 / 0.7901
WET_ARGON = 0.97 * 0.0093 * 0.791 / 0.7901


def flat(value, times=(0, 10)):
    return Series(times, [value] * len(times))


def line(
    flow=1.0,
    oxygen=0.2095,
    carbon_dioxide=0.0004,
    *,
    name="air",
    inert=None,
    water=None,
    flow_basis=DRY,
    fraction_basis=DRY,
    source=FlowSource.MEASURED,
):
    return InletLine(
        name, flat(flow), source, flow_basis, fraction_basis, oxygen, carbon_dioxide, inert, water
    )


def outlet(
    basis,
    oxygen,
    carbon_dioxide,
    *,
    flow=None,
    flow_basis=None,
    inert_gas=None,
    inert=None,
    water=None,
):
    return Outlet(basis, oxygen, carbon_dioxide, flow, flow_basis, inert_gas, inert, water)


def wet_outlet(**measured):
    return outlet(WET, flat(0.18915), flat(0.01358), **measured)


def totals(inlets, out, gap=10):
    result = gas_totals_from_composition(inlets, out, max_bracket_gap_hours=gap)
    assert isinstance(result, GasTotals), result
    return result


def per_hour(result):
    uptake, release = result.net_oxygen_uptake_g, result.net_carbon_dioxide_release_g
    hours = uptake.times_hours[-1] - uptake.times_hours[0]
    return (
        uptake.values[-1] / OXYGEN_G_PER_MOL / hours,
        release.values[-1] / CARBON_DIOXIDE_G_PER_MOL / hours,
    )


@pytest.mark.reference
def test_a_wet_outlet_gives_one_exchange_by_remainder_inert_ratio_or_measured_flow():
    remainder = totals([line()], wet_outlet(water=flat(0.03)))
    assert (remainder.form, remainder.outlet_flow_method) == (
        GasForm.COMPOSITION,
        OutletFlowMethod.REMAINDER,
    )
    rates = per_hour(remainder)
    assert rates == pytest.approx((0.0147219, 0.0135841), abs=5e-8)
    rq = respiratory_quotient(remainder, 0, 10, max_bracket_gap_hours=10)
    assert rq == pytest.approx(0.922714, abs=5e-7)

    nitrogen = totals(
        [line(inert=0.7808)], wet_outlet(inert_gas=InertGas.NITROGEN, inert=flat(WET_NITROGEN))
    )
    argon = totals(
        [line(inert=0.0093)], wet_outlet(inert_gas=InertGas.ARGON, inert=flat(WET_ARGON))
    )
    for ratio, gas in ((nitrogen, InertGas.NITROGEN), (argon, InertGas.ARGON)):
        assert (ratio.outlet_flow_method, ratio.inert_gas) == (OutletFlowMethod.INERT_RATIO, gas)
        assert per_hour(ratio) == pytest.approx(rates, abs=1e-9)

    measured = totals(
        [line(inert=0.7808)],
        wet_outlet(
            flow=flat(0.7901 / 0.76727),
            flow_basis=WET,
            inert_gas=InertGas.NITROGEN,
            inert=flat(WET_NITROGEN),
        ),
    )
    assert (measured.outlet_flow_method, measured.inert_gas) == (OutletFlowMethod.MEASURED, None)
    assert per_hour(measured) == pytest.approx(rates, abs=1e-9)

    unresolved = gas_totals_from_composition([line()], wet_outlet(), max_bracket_gap_hours=10)
    assert unresolved == Refusal(RefusalReason.GAS_BASIS_UNRESOLVED)


def test_the_wet_outlet_read_as_dry_records_the_error_the_declaration_prevents():
    misread = per_hour(totals([line()], outlet(DRY, flat(0.18915), flat(0.01358))))
    assert misread == pytest.approx((0.0220511, 0.0130579), abs=5e-8)
    assert misread[0] / 0.0147219 - 1 == pytest.approx(0.4978, abs=5e-5)
    assert misread[1] / 0.0135841 - 1 == pytest.approx(-0.0387, abs=5e-5)


def test_a_flow_and_fractions_on_different_bases_need_the_stream_water_fraction():
    out = wet_outlet(water=flat(0.03))
    dry_line = per_hour(totals([line()], out))
    wet_fractions = {"oxygen": 0.20531, "carbon_dioxide": 0.000392, "fraction_basis": WET}
    unconverted = gas_totals_from_composition(
        [line(**wet_fractions)], out, max_bracket_gap_hours=10
    )
    assert unconverted == Refusal(RefusalReason.GAS_BASIS_UNRESOLVED)
    converted = totals([line(**wet_fractions, water=flat(0.02))], out)
    assert per_hour(converted) == pytest.approx(dry_line, abs=1e-9)

    dry_flow = {"flow": flat(0.7901 / 0.7910), "flow_basis": DRY}
    assert gas_totals_from_composition(
        [line()], wet_outlet(**dry_flow), max_bracket_gap_hours=10
    ) == Refusal(RefusalReason.GAS_BASIS_UNRESOLVED)
    measured = totals([line()], wet_outlet(**dry_flow, water=flat(0.03)))
    assert measured.outlet_flow_method is OutletFlowMethod.MEASURED
    assert per_hour(measured) == pytest.approx(dry_line, abs=1e-9)


def test_a_water_fraction_that_leaves_no_dry_gas_is_refused_at_that_time():
    water = Series((0, 5, 10), (0.03, 1.0, 0.03))
    out = wet_outlet(flow=flat(1.0), flow_basis=DRY, water=water)
    assert gas_totals_from_composition([line()], out, max_bracket_gap_hours=10) == Refusal(
        RefusalReason.OUT_OF_RANGE, Channel.DELIVERED, "oxygen", 5
    )


def test_two_inlet_lines_are_summed_and_a_setpoint_line_is_named():
    out = outlet(DRY, flat(0.25), flat(0.02))
    enrichment = line(0.1, 1.0, 0.0, name="oxygen")
    two = totals([line(), enrichment], out)
    assert (two.outlet_flow_method, two.setpoint_lines) == (OutletFlowMethod.REMAINDER, ())
    assert per_hour(two) == pytest.approx((0.0389178, 0.0212466), abs=5e-8)

    one = totals([line(1.1)], out)
    assert per_hour(one)[0] == pytest.approx(-0.0671904, abs=5e-8)
    given_back = -one.net_oxygen_uptake_g.values[-1]
    assert [(span.start_hours, span.end_hours) for span in one.oxygen_given_back] == [(0, 10)]
    assert one.oxygen_given_back[0].amount_g == pytest.approx(given_back, rel=1e-12)

    setpoint = totals([line(source=FlowSource.SETPOINT), enrichment], out)
    assert setpoint.setpoint_lines == ("air",)
    assert per_hour(setpoint) == per_hour(two)


def test_constant_flow_and_fractions_give_totals_that_grow_as_the_rate_times_the_hours():
    times = (0, 2.5, 5, 10)
    result = totals([line(2.0, 0.25, 0.0)], outlet(DRY, flat(0.125, times), flat(0.125)))
    assert result.net_oxygen_uptake_g.times_hours == times
    assert result.net_oxygen_uptake_g.values == pytest.approx(
        [0.25 * hours * OXYGEN_G_PER_MOL for hours in times], rel=1e-12
    )
    assert result.net_carbon_dioxide_release_g.values == pytest.approx(
        [0.25 * hours * CARBON_DIOXIDE_G_PER_MOL for hours in times], rel=1e-12
    )


def test_an_inlet_and_outlet_of_equal_composition_exchange_nothing():
    same = {"oxygen": flat(0.25), "carbon_dioxide": flat(0.0625)}
    for inert, measured in (
        (None, {}),
        (0.6875, {"inert_gas": InertGas.NITROGEN, "inert": flat(0.6875)}),
    ):
        result = totals([line(2.0, 0.25, 0.0625, inert=inert)], outlet(DRY, **same, **measured))
        for series in (result.net_oxygen_uptake_g, result.net_carbon_dioxide_release_g):
            assert series.values == (0, 0)
        assert (result.oxygen_given_back, result.carbon_dioxide_taken_up) == ((), ())


def test_an_outlet_with_no_conserved_gas_left_is_refused_at_that_time():
    times = (0, 1, 2)
    inlets = [line(inert=0.7808)]
    carbon_dioxide = flat(0.25, times)
    for out, time in (
        (outlet(DRY, Series(times, [0.2, 0.75, 0.2]), carbon_dioxide), 1),
        (
            outlet(
                WET,
                Series(times, [0.2, 0.5, 0.2]),
                carbon_dioxide,
                water=Series(times, [0.03, 0.25, 0.03]),
            ),
            1,
        ),
        (
            outlet(
                DRY,
                flat(0.19, times),
                flat(0.01, times),
                inert_gas=InertGas.NITROGEN,
                inert=Series(times, [0.78, 0.78, 0.0]),
            ),
            2,
        ),
    ):
        assert gas_totals_from_composition(inlets, out, max_bracket_gap_hours=10) == Refusal(
            RefusalReason.NON_POSITIVE_OUTLET_INERT, time_hours=time
        )


@pytest.mark.reference
@pytest.mark.parametrize(
    ("basis", "oxygen", "co2", "nitrogen", "water", "rates"),
    [
        (DRY, 15.00, 5.07, 79.93, None, (0.04, 0.0507)),
        (WET, 16.00, 0.12, 80.54, 3.34, (0.03, 0.0012)),
    ],
)
def test_outlet_percentages_totaling_one_hundred_survive_conversion(
    basis, oxygen, co2, nitrogen, water, rates
):
    inlet = line(oxygen=0.19, carbon_dioxide=0, inert=nitrogen / 100)
    out = outlet(
        basis,
        flat(oxygen / 100),
        flat(co2 / 100),
        inert_gas=InertGas.NITROGEN,
        inert=flat(nitrogen / 100),
        water=None if water is None else flat(water / 100),
    )
    assert per_hour(totals([inlet], out)) == pytest.approx(rates)


@pytest.mark.reference
@pytest.mark.parametrize("path", ["lines.air", "outlet"])
@pytest.mark.parametrize("flow_basis", [DRY, WET])
def test_a_wet_composition_that_sums_above_one_is_refused(path, flow_basis):
    times = (0, 5, 10)
    water = Series(times, (0.05, 0.12, 0.05))
    if path == "lines.air":
        inlet = line(
            oxygen=0.80, carbon_dioxide=0.10, flow_basis=flow_basis, fraction_basis=WET, water=water
        )
        out = outlet(DRY, flat(0.19), flat(0.01))
    else:
        inlet = line()
        out = outlet(WET, flat(0.80), flat(0.10), flow=flat(1), flow_basis=flow_basis, water=water)

    assert gas_totals_from_composition([inlet], out, max_bracket_gap_hours=10) == (
        GasFractionRefusal(RefusalReason.OUT_OF_RANGE, time_hours=5, path=path)
    )


def test_the_totals_run_over_the_readings_every_series_covers_and_cap_only_those_segments():
    inlets = [
        InletLine(
            "air",
            Series([0, 4, 8], [1.0, 1.0, 1.0]),
            FlowSource.MEASURED,
            DRY,
            DRY,
            0.2095,
            0.0004,
            None,
            None,
        )
    ]
    oxygen = Series([2, 3, 8, 12], [0.19] * 4)
    carbon_dioxide = Series([-10, 1, 9, 20], [0.015] * 4)
    result = totals(inlets, outlet(DRY, oxygen, carbon_dioxide), gap=8)
    assert result.net_oxygen_uptake_g.times_hours == (2, 3, 4, 8)
    assert gas_totals_from_composition(
        inlets, outlet(DRY, oxygen, carbon_dioxide), max_bracket_gap_hours=7
    ) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE,
        Channel.REMOVED,
        "carbon_dioxide",
        segment_start_hours=1,
        segment_end_hours=9,
    )
    assert gas_totals_from_composition(
        inlets,
        outlet(DRY, Series([0, 5, 5, 10], [0.19] * 4), flat(0.015)),
        max_bracket_gap_hours=10,
    ) == Refusal(RefusalReason.REPEATED_TIME, Channel.DELIVERED, "oxygen", 5)
    assert gas_totals_from_composition(
        inlets,
        outlet(DRY, Series([11, 12], [0.19] * 2), flat(0.015, (11, 12))),
        max_bracket_gap_hours=10,
    ) == Refusal(RefusalReason.NO_SHARED_INTERVAL)


def test_malformed_gas_inputs_are_the_callers_defect():
    dry_outlet = outlet(DRY, flat(0.2), flat(0.01))
    air, other_air = line(), line()
    for build, reason in (
        (lambda: outlet(DRY, flat(0.2), flat(0.01), flow=flat(1.0)), "outlet flow.*basis"),
        (lambda: outlet(DRY, flat(0.2), flat(0.01), inert=flat(0.78)), "inert fraction.*gas"),
        (lambda: outlet("moist", flat(0.2), flat(0.01)), "moist.*GasBasis"),
        (lambda: line(oxygen=float("nan")), "oxygen.*NaN"),
        (lambda: line(name=" "), "inlet line.*name"),
        (
            lambda: gas_totals_from_composition([], dry_outlet, max_bracket_gap_hours=10),
            "one or more inlet",
        ),
        (
            lambda: gas_totals_from_composition(
                [air, other_air], dry_outlet, max_bracket_gap_hours=10
            ),
            "own name",
        ),
        (
            lambda: gas_totals_from_composition([air], dry_outlet, max_bracket_gap_hours=-1),
            "max_bracket_gap_hours.*negative",
        ),
    ):
        with pytest.raises(ValueError, match=reason):
            build()
