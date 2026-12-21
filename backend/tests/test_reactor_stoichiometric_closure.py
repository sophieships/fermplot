"""Gas exchange and elemental closure against a hand-balanced aerobic reaction."""

import pytest

from app.core.composition import FormulaKind, read_formula
from app.services.balance.kernel import (
    ClosureEntry,
    ControllerVolume,
    Coverage,
    Element,
    ElementClosure,
    FlowSource,
    GasBasis,
    GasTotals,
    InletLine,
    Outlet,
    ReactorRecord,
    Series,
    SpeciesSort,
    element_closure,
    gas_totals_from_composition,
    respiratory_quotient,
)


@pytest.mark.reference
@pytest.mark.parametrize(
    ("biomass_g", "carbon_ratio", "carbon_deficit", "electron_ratio", "electron_deficit"),
    [
        pytest.param(49.2526, 1.0, 0.0, 1.0, 0.0, id="balanced"),
        pytest.param(43.096025, 0.958333333333, 0.25, 0.95625, 1.05, id="underreported-biomass"),
        pytest.param(55.409175, 1.041666666667, -0.25, 1.04375, -1.05, id="overreported-biomass"),
    ],
)
def test_aerobic_glucose_stoichiometry_closes_carbon_and_electrons(
    biomass_g, carbon_ratio, carbon_deficit, electron_ratio, electron_deficit
):
    # C6H12O6 + 3.9 O2 + 0.4 NH3 -> 2 CH1.8O0.5N0.2 + 4 CO2 + 4.8 H2O.
    # One reaction over 10 h leaves 7.9 mol/h inert, 1.61 mol/h O2, and 0.50 mol/h CO2.
    hours = [0, 10]
    dry = GasBasis.DRY
    inlet = InletLine(
        "air", Series(hours, [10, 10]), FlowSource.MEASURED, dry, dry, 0.20, 0.01, None, None
    )
    outlet = Outlet(
        dry,
        Series(hours, [1.61 / 10.01] * 2),
        Series(hours, [0.50 / 10.01] * 2),
        None,
        None,
        None,
        None,
        None,
    )
    gas = gas_totals_from_composition([inlet], outlet, max_bracket_gap_hours=10)
    assert isinstance(gas, GasTotals), gas
    assert respiratory_quotient(gas, 0, 10, max_bracket_gap_hours=10) == pytest.approx(
        1.025641025641
    )

    record = ReactorRecord(
        volume=ControllerVolume(Series(hours, [1, 1])),
        concentrations_g_per_l={
            "glucose": Series(hours, [180.156, 0]),
            "ammonia": Series(hours, [6.8124, 0]),
            "biomass": Series(hours, [0, biomass_g]),
        },
        delivered_g={"oxygen": gas.net_oxygen_uptake_g},
        removed_g={"carbon_dioxide": gas.net_carbon_dioxide_release_g},
        sorts={"oxygen": SpeciesSort.FLOW_ONLY, "carbon_dioxide": SpeciesSort.FLOW_ONLY},
    )
    species = {
        name: ClosureEntry(read_formula(formula, kind))
        for name, formula, kind in (
            ("glucose", "C6H12O6", FormulaKind.MOLECULAR),
            ("ammonia", "NH3", FormulaKind.MOLECULAR),
            ("biomass", "CH1.8O0.5N0.2", FormulaKind.EMPIRICAL),
            ("carbon_dioxide", "CO2", FormulaKind.MOLECULAR),
            ("oxygen", "O2", FormulaKind.MOLECULAR),
        )
    }
    carbon = element_closure(
        record, species, Element.CARBON, 0, 10, absent=(), max_bracket_gap_hours=10
    )
    electrons = element_closure(
        record, species, Element.ELECTRONS, 0, 10, absent=(), max_bracket_gap_hours=10
    )
    assert isinstance(carbon, ElementClosure), carbon
    assert isinstance(electrons, ElementClosure), electrons

    assert (carbon.start_hours, carbon.end_hours, carbon.coverage) == (0, 10, Coverage.COMPLETE)
    assert (electrons.start_hours, electrons.end_hours, electrons.coverage) == (
        0,
        10,
        Coverage.COMPLETE,
    )
    assert (carbon.totals.closure, carbon.totals.unaccounted_mol) == pytest.approx(
        (carbon_ratio, carbon_deficit)
    )
    assert (electrons.totals.closure, electrons.totals.unaccounted_mol) == pytest.approx(
        (electron_ratio, electron_deficit)
    )
