"""Independent molar and mass ledgers for the reactor contracts."""

from fractions import Fraction

import pytest
from test_reactor_gas import DRY, WET, flat, line, outlet, totals

from app.core.composition import FormulaKind, read_formula
from app.schemas.do_calibration import DOCalibrationDeclare
from app.schemas.run_gas import GasPoint
from app.services.balance.kernel import (
    ClosureEntry,
    ControllerVolume,
    DensitySeries,
    Element,
    ElementClosure,
    InertGas,
    MassClosure,
    MeasuredVolume,
    ReactorRecord,
    Series,
    SpeciesSort,
    VolumeReading,
    composition_rates,
    element_closure,
    mass_closure,
    respiratory_quotient,
)
from app.services.off_gas_rates import derived_gas_series, oxygen_transfer_series

pytestmark = pytest.mark.reference


@pytest.mark.parametrize(
    ("element", "input_mol", "output_mol", "inventory_mol"),
    [
        (Element.CARBON, 0.42, 0.22, 0.20),
        (Element.NITROGEN, 0.21, 0.01, 0.20),
        (Element.ELECTRONS, 1.26, 0.66, 0.60),
    ],
)
def test_charged_product_closes_after_a_draw_feed_and_volume_change(
    element, input_mol, output_mol, inventory_mol
):
    # C2H5NO2 + 3/2 O2 + H+ -> 2 CO2 + NH4+ + H2O. The proton has zero reduction degree.
    # Of 0.20 mol glycine, 0.01 leaves, 0.01 enters, and 0.10 mol reacts.
    record = ReactorRecord(
        volume=ControllerVolume(Series([0, 1], [2, 2.5])),
        concentrations_g_per_l={
            "glycine": Series([0, 1], [7.5067, 3.00268]),
            "ammonium": Series([0, 1], [0, 0.72156]),
        },
        withdrawals=((0, 0.1),),
        delivered_g={"glycine": ((0.5, 0.75067),), "oxygen": Series([0, 1], [0, 4.7997])},
        removed_g={"carbon_dioxide": Series([0, 1], [0, 8.8018])},
        sorts={"oxygen": SpeciesSort.FLOW_ONLY, "carbon_dioxide": SpeciesSort.FLOW_ONLY},
    )
    species = {
        name: ClosureEntry(read_formula(formula, FormulaKind.MOLECULAR, charge=charge))
        for name, formula, charge in (
            ("glycine", "C2H5NO2", 0),
            ("ammonium", "NH4", 1),
            ("oxygen", "O2", 0),
            ("carbon_dioxide", "CO2", 0),
        )
    }
    result = element_closure(record, species, element, 0, 1, absent=(), max_bracket_gap_hours=1)
    assert isinstance(result, ElementClosure), result
    ledger = result.totals
    assert (ledger.in_mol, ledger.out_mol, ledger.accumulated_mol) == pytest.approx(
        (input_mol, output_mol, inventory_mol), abs=1e-12
    )
    assert (ledger.closure, ledger.unaccounted_mol) == pytest.approx((1, 0), abs=1e-12)


def test_broth_mass_closes_with_independent_density_and_sampling_clocks():
    # The density integral contributes 30.3 + 20.6 + 41.2 g. The partial harvest adds 103 g.
    record = ReactorRecord(
        volume=MeasuredVolume(Series([0, 4], [2, 2.5]), VolumeReading.UNGASSED_VOLUME),
        concentrations_g_per_l={},
        sampled_volume_l=Series([0, 1, 4], [0, 0.03, 0.09]),
        harvested=((3, 0.1),),
    )
    result = mass_closure(
        record,
        0,
        4,
        density=DensitySeries(Series([0, 2, 4], [1000, 1040, 1020])),
        delivered_g={"feed": Series([0, 4], [20, 770]), "base": ((1, 2.1),)},
        gas_exchange_g={
            "oxygen": Series([0, 4], [1, 5]),
            "carbon_dioxide": Series([0, 4], [3, 12]),
        },
        evaporation=0.5,
        absent=(),
        max_bracket_gap_hours=4,
    )
    assert isinstance(result, MassClosure), result
    assert result.sampled_g == pytest.approx(195.1)
    assert (result.start_mass_g, result.calculated_end_mass_g, result.measured_end_mass_g) == (
        2000,
        2550,
        2550,
    )
    assert (result.closure, result.unaccounted_g) == pytest.approx((1, 0), abs=1e-12)


@pytest.mark.parametrize("method", ["measured", "inert_ratio", "remainder"])
def test_mixed_bases_conserve_inert_flow_and_recover_the_same_molar_exchange(method):
    # Inlet O2, CO2 and inert flows are 0.9, 0.0395 and 3.0105 mol/h.
    # The 4 mol/h dry outlet carries 0.75, 0.2395 and 3.0105 mol/h respectively.
    lines = [
        line(3, 0.2, 0.01, flow_basis=WET, inert=0.79, water=flat(0.05)),
        line(1.1, 0.285, 0.0095, name="blend", fraction_basis=WET, inert=0.6555, water=flat(0.05)),
    ]
    out = outlet(
        WET,
        flat(0.18),
        flat(0.05748),
        water=flat(0.04),
        flow=flat(4) if method == "measured" else None,
        flow_basis=DRY if method == "measured" else None,
        inert_gas=InertGas.NITROGEN if method == "inert_ratio" else None,
        inert=flat(0.72252) if method == "inert_ratio" else None,
    )
    exchange = totals(lines, out)
    assert exchange.outlet_flow_method == method
    assert exchange.net_oxygen_uptake_g.values[-1] == pytest.approx(47.997, abs=1e-10)
    assert exchange.net_carbon_dioxide_release_g.values[-1] == pytest.approx(88.018, abs=1e-10)
    assert respiratory_quotient(exchange, 0, 10, max_bracket_gap_hours=10) == pytest.approx(
        Fraction(4, 3), abs=1e-12
    )
    rates = composition_rates(lines, out, [0, 1])
    series = {s.metric: s.points for s in derived_gas_series([0, 1], rates, lambda _: 2.5)}
    assert (series["our"][1].value, series["cer"][1].value) == pytest.approx((60, 80))
    assert series["rq"][1].value == pytest.approx(Fraction(4, 3))


def test_transfer_uses_distinct_calibration_and_head_pressures():
    # USGS 2011.03 equations 7 and 9–11 give C*cal = 0.257203714598 mmol/L and d = 0.641421085396.
    calibration = DOCalibrationDeclare(
        temperature_c=25, pressure_atm=0.95, oxygen_fraction=0.22, head_pressure_atm=1.1
    )
    capacity, kla = oxygen_transfer_series(
        [0, 1],
        [GasPoint(time_hours=t, value=60) for t in (0, 1)],
        [0.1875, 0.1875],
        lambda _start, _end: (35, 0),
        calibration,
        frozenset(),
    )
    assert capacity.points[1].value == pytest.approx(93.542294393, abs=1e-8)
    assert kla.points[1].value == pytest.approx(363.689515679, abs=1e-8)
