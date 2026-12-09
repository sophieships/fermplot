"""Element closure on hand-built runs: an anaerobic batch and an aerobic fed-batch.

Every expected value is worked out by hand in moles. A record's grams are moles times the
molar mass of the species' formula, and the fed-batch's concentrations are mol/L times it.
"""

from dataclasses import replace

import pytest

from app.core.composition import ElementFractions, FormulaKind, molar_mass, read_formula
from app.services.balance.kernel.elements import (
    Basis,
    ClosureEntry,
    Coverage,
    Element,
    ElementClosure,
    UsedByCells,
    element_closure,
)
from app.services.balance.kernel.record import (
    ControllerVolume,
    MeasuredVolume,
    ReactorRecord,
    SampleOrder,
    Series,
    SpeciesSort,
    VolumeReading,
    VolumeSource,
    WithdrawalSource,
)
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason

MOLECULAR = FormulaKind.MOLECULAR
FORMULAS = {
    "glucose": read_formula("C6H12O6", MOLECULAR),
    "ethanol": read_formula("C2H6O", MOLECULAR),
    "biomass": read_formula("CH1.8O0.5N0.2", FormulaKind.EMPIRICAL),
    "glycerol": read_formula("C3H8O3", MOLECULAR),
    "acetate": read_formula("C2H3O2", MOLECULAR, charge=-1),
    "ammonium": read_formula("NH4", MOLECULAR, charge=1),
    "carbon_dioxide": read_formula("CO2", MOLECULAR),
    "oxygen": read_formula("O2", MOLECULAR),
    "mops": read_formula("C7H15NO4S", MOLECULAR),
    "citrate": read_formula("C6H5O7", MOLECULAR, charge=-3),
    "edta": read_formula("C10H16N2O8", MOLECULAR),
}
FLOW_ONLY = SpeciesSort.FLOW_ONLY
SIX_PLACES = 5e-7


def _g(species, moles):
    return moles * molar_mass(FORMULAS[species])


def _entries(*names):
    return {name: ClosureEntry(FORMULAS[name]) for name in names}


def _close(record, species, element, *, absent=(), gap=5):
    entries = species if isinstance(species, dict) else _entries(*species)
    return element_closure(
        record, entries, element, 0, 10, absent=set(absent), max_bracket_gap_hours=gap
    )


def _value(result):
    assert isinstance(result, ElementClosure), result
    return result


ANAEROBIC = ("glucose", "ethanol", "biomass", "carbon_dioxide")
LITRE = ControllerVolume(Series([0, 5, 10], [1.0, 1.0, 1.0]))


def _anaerobic(*, volume=LITRE, removed=True, oxygen=None):
    co2 = Series([0, 5, 10], [0.0, _g("carbon_dioxide", 0.9), _g("carbon_dioxide", 1.8)])
    delivered = {"glucose": [(5, _g("glucose", 1.0))]}
    sorts = {"carbon_dioxide": FLOW_ONLY}
    if oxygen is not None:
        delivered["oxygen"], sorts["oxygen"] = oxygen, FLOW_ONLY
    return ReactorRecord(
        volume=volume,
        concentrations_g_per_l={
            "glucose": Series([0, 10], [0.0, 0.0]),
            "ethanol": Series([0, 10], [0.0, _g("ethanol", 1.8)]),
            "biomass": Series([0, 10], [0.0, _g("biomass", 0.5)]),
        },
        delivered_g=delivered,
        removed_g={"carbon_dioxide": co2} if removed else {},
        sorts=sorts,
    )


@pytest.mark.core
@pytest.mark.parametrize(
    ("sugar_end", "biomass_end", "co2", "ratio", "unaccounted", "reason"),
    [
        (90, 5.5, 3, 0.8, 2, None),
        (98, 1.5, 0, None, 1, RefusalReason.TOO_LITTLE_CONSUMED_TO_JUDGE),
    ],
)
def test_batch_carbon_closure_uses_consumed_sugar(
    sugar_end, biomass_end, co2, ratio, unaccounted, reason
):
    record = ReactorRecord(
        volume=LITRE,
        concentrations_g_per_l={
            "glucose": Series([0, 10], [_g("glucose", 100 / 6), _g("glucose", sugar_end / 6)]),
            "biomass": Series([0, 10], [_g("biomass", 0.5), _g("biomass", biomass_end)]),
        },
        removed_g={"carbon_dioxide": Series([0, 5, 10], [0, 0, _g("carbon_dioxide", co2)])},
        sorts={"carbon_dioxide": FLOW_ONLY},
    )
    species = ("glucose", "biomass", "carbon_dioxide")
    totals = _value(_close(record, species, Element.CARBON)).totals
    assert totals.closure == (pytest.approx(ratio) if ratio is not None else None)
    assert totals.closure_withheld == reason
    assert totals.unaccounted_mol == pytest.approx(unaccounted)


def test_a_fed_batch_with_little_residual_sugar_has_similar_ratios_on_both_bases():
    base = _anaerobic()
    record = replace(
        base,
        concentrations_g_per_l={
            **base.concentrations_g_per_l,
            "glucose": Series([0, 10], [0, _g("glucose", 0.01 / 6)]),
        },
    )
    totals = _value(_close(record, ANAEROBIC, Element.CARBON)).totals
    inventory_ratio = (totals.out_mol + totals.accumulated_mol) / totals.in_mol
    assert inventory_ratio == pytest.approx(5.91 / 6)
    assert totals.closure == pytest.approx(5.9 / 5.99)
    assert totals.closure == pytest.approx(inventory_ratio, abs=0.0001)


@pytest.mark.core
def test_an_anaerobic_batch_closes_carbon_and_electrons_with_their_unaccounted_moles():
    record = _anaerobic()
    carbon = _value(_close(record, ANAEROBIC, Element.CARBON, absent={"oxygen"}))
    electrons = _value(_close(record, ANAEROBIC, Element.ELECTRONS, absent={"oxygen"}))
    totals = carbon.totals
    assert (totals.in_mol, totals.out_mol, totals.accumulated_mol) == pytest.approx((6, 1.8, 4.1))
    assert totals.closure == pytest.approx(0.983333, abs=SIX_PLACES)
    assert totals.unaccounted_mol == pytest.approx(0.1)
    totals = electrons.totals
    assert (totals.in_mol, totals.oxygen_mol, totals.accumulated_mol) == pytest.approx(
        (24, 0, 23.7)
    )
    assert (totals.closure, totals.unaccounted_mol) == pytest.approx((0.9875, 0.3))
    assert (carbon.coverage, electrons.coverage) == (Coverage.COMPLETE, Coverage.COMPLETE)
    assert carbon.missing_terms == electrons.missing_terms == ()


def test_without_carbon_dioxide_the_carbon_closure_is_partial_and_electrons_do_not_move():
    record = _anaerobic(removed=False)
    for species in (ANAEROBIC[:3], ANAEROBIC):
        carbon = _value(_close(record, species, Element.CARBON, absent={"oxygen"}))
        assert carbon.totals.closure == pytest.approx(0.683333, abs=SIX_PLACES)
        assert carbon.totals.unaccounted_mol == pytest.approx(1.9)
        assert (carbon.coverage, carbon.missing_terms) == (Coverage.PARTIAL, ("carbon_dioxide",))
    electrons = _value(_close(record, ANAEROBIC[:3], Element.ELECTRONS, absent={"oxygen"}))
    assert (electrons.totals.closure, electrons.coverage) == (
        pytest.approx(0.9875),
        Coverage.COMPLETE,
    )


def test_an_oxygen_series_with_a_gap_refuses_electrons_and_leaves_carbon():
    record = _anaerobic(oxygen=Series([0, 2, 12], [0.0, 0.0, 0.0]))
    species = (*ANAEROBIC, "oxygen")
    assert _close(record, species, Element.ELECTRONS) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE,
        Channel.DELIVERED,
        "oxygen",
        segment_start_hours=2,
        segment_end_hours=12,
    )
    carbon = _value(_close(record, species, Element.CARBON))
    assert carbon.totals.closure == pytest.approx(0.983333, abs=SIX_PLACES)


def test_the_closure_reads_a_volume_of_any_source_and_names_it():
    measured = MeasuredVolume(Series([0, 5, 10], [1.0, 1.0, 1.0]), VolumeReading.UNGASSED_VOLUME)
    for volume, source in ((LITRE, VolumeSource.CONTROLLER), (measured, VolumeSource.MEASURED)):
        carbon = _value(
            _close(_anaerobic(volume=volume), ANAEROBIC, Element.CARBON, absent={"oxygen"})
        )
        assert carbon.totals.closure == pytest.approx(0.983333, abs=SIX_PLACES)
        assert carbon.volume_source is source


def test_a_net_oxygen_release_counts_as_consumed_electrons():
    given_back = _g("oxygen", 0.5)
    record = _anaerobic(oxygen=Series([0, 5, 10], [0.0, given_back, -given_back]))
    totals = _value(_close(record, (*ANAEROBIC, "oxygen"), Element.ELECTRONS)).totals
    assert (totals.in_mol, totals.oxygen_mol) == pytest.approx((24, -2))
    assert (totals.closure, totals.unaccounted_mol) == pytest.approx((23.7 / 26, 2.3))


def test_a_species_without_the_element_neither_narrows_nor_refuses_its_closure():
    base = _anaerobic()
    ammonium = Series([0, 5], [1.0, 0.5])
    record = replace(
        base, concentrations_g_per_l={**base.concentrations_g_per_l, "ammonium": ammonium}
    )
    species = (*ANAEROBIC, "ammonium")
    for element in (Element.CARBON, Element.ELECTRONS):
        closure = _value(_close(record, species, element, absent={"oxygen"}))
        assert (closure.start_hours, closure.end_hours) == (0, 10)
        assert "ammonium" not in closure.basis
    assert _close(record, species, Element.NITROGEN) == Refusal(RefusalReason.NO_SHARED_INTERVAL)


def test_each_species_names_its_basis_and_a_liquid_basis_is_read_as_given():
    record = replace(_anaerobic(), liquid_fractions={"ethanol": Series([0, 10], [0.9, 0.9])})
    carbon = _value(_close(record, ANAEROBIC, Element.CARBON, absent={"oxygen"}))
    assert carbon.basis == {
        "glucose": Basis.BROTH,
        "ethanol": Basis.LIQUID,
        "biomass": Basis.BROTH,
        "carbon_dioxide": Basis.BROTH,
    }
    assert carbon.totals.closure == pytest.approx((1.8 + 3.6 * 0.9 + 0.5) / 6)


TIMES = [0, 3, 6, 10]
MOL_PER_L = {
    "glucose": [0.10, 0.05, 0.02, 0.01],
    "biomass": [0.02, 0.6, 1.1, 1.3],
    "glycerol": [0.0, 0.01, 0.03, 0.05],
    "acetate": [0.0, 0.005, 0.01, 0.01],
    "ammonium": [0.10, 0.08, 0.06, 0.05],
}
DELIVERED_MOL = {"glucose": [0, 0.2, 0.4, 0.6], "ammonium": [0, 0.15, 0.30, 0.42]}
GAS_MOL = {"oxygen": [0, 0.4, 0.9, 1.45], "carbon_dioxide": [0, 0.4, 0.9, 1.582]}
FED_BATCH = (*MOL_PER_L, *GAS_MOL)


def _series(species, values):
    return Series(TIMES, [_g(species, value) for value in values])


def _fed_batch(*, gas=True, samples=True):
    return ReactorRecord(
        volume=MeasuredVolume(Series(TIMES, [1.0, 1.2, 1.4, 1.6]), VolumeReading.UNGASSED_VOLUME),
        concentrations_g_per_l={name: _series(name, c) for name, c in MOL_PER_L.items()},
        withdrawals=[(3, 0.05), (6, 0.05), (10, 0.05)] if samples else None,
        sample_order=SampleOrder.AFTER,
        delivered_g={name: _series(name, n) for name, n in DELIVERED_MOL.items()}
        | ({"oxygen": _series("oxygen", GAS_MOL["oxygen"])} if gas else {}),
        removed_g={"carbon_dioxide": _series("carbon_dioxide", GAS_MOL["carbon_dioxide"])}
        if gas
        else {},
        sorts={"oxygen": FLOW_ONLY, "carbon_dioxide": FLOW_ONLY} if gas else {},
    )


def _closures(record=None, species=FED_BATCH):
    record = record or _fed_batch()
    return {element: _value(_close(record, species, element, gap=4)) for element in Element}


@pytest.mark.parametrize(
    ("element", "terms", "closure"),
    [
        (Element.CARBON, (4.22, 1.772, 2.448, 0), 1.0),
        (Element.NITROGEN, (0.524, 0.0395, 0.496, -0.0115), 0.442 / 0.4305),
        (Element.ELECTRONS, (16.884, 6.599, 10.368, -0.083), 16.403 / 16.32),
    ],
)
def test_a_fed_batch_closes_each_element_as_the_hand_calculation_does(element, terms, closure):
    result = _closures()[element]
    totals = result.totals
    assert (totals.in_mol, totals.out_mol, totals.accumulated_mol, totals.unaccounted_mol) == (
        pytest.approx(terms, abs=1e-9)
    )
    assert totals.closure == pytest.approx(closure, abs=SIX_PLACES)
    assert (result.coverage, result.withdrawal_source) == (
        Coverage.COMPLETE,
        WithdrawalSource.SAMPLES,
    )


def test_the_closure_is_reported_from_the_first_shared_time_to_each_later_one():
    carbon = _closures()[Element.CARBON]
    assert [at.end_hours for at in carbon.through_run] == [3, 6, 10]
    totals = [at.totals for at in carbon.through_run]
    assert [t.closure for t in totals] == pytest.approx([1.18 / 1.425, 2.6665 / 2.811, 1])
    assert [t.unaccounted_mol for t in totals] == pytest.approx([0.245, 0.1445, 0], abs=1e-9)
    assert totals[-1] == carbon.totals


def test_leaving_the_by_product_out_lowers_carbon_and_electrons_and_not_nitrogen():
    full = _closures()
    without = _closures(species=tuple(name for name in FED_BATCH if name != "acetate"))
    closure = {element: without[element].totals.closure for element in Element}
    assert closure[Element.CARBON] == pytest.approx(1 - 0.0345 / 4.08)
    assert closure[Element.ELECTRONS] == pytest.approx(1 - 0.055 / 16.32)
    assert closure[Element.NITROGEN] == full[Element.NITROGEN].totals.closure
    for element in (Element.CARBON, Element.ELECTRONS):
        assert closure[element] < full[element].totals.closure


def test_leaving_the_samples_out_lowers_every_closure_and_is_reported():
    full = _closures()
    unsampled = _closures(_fed_batch(samples=False))
    expected = {
        Element.CARBON: 1 - 0.19 / 4.104,
        Element.NITROGEN: 1 - 0.028 / 0.44,
        Element.ELECTRONS: 1 - 0.716 / 16.416,
    }
    for element, closure in expected.items():
        result = unsampled[element]
        assert result.totals.closure == pytest.approx(closure, abs=SIX_PLACES)
        assert result.totals.closure < full[element].totals.closure
        assert (result.withdrawal_source, result.coverage) == (
            WithdrawalSource.NOT_SUPPLIED,
            Coverage.COMPLETE,
        )


def test_a_run_with_no_gas_series_is_partial_below_one_by_the_share_the_gas_carried():
    closures = _closures(_fed_batch(gas=False), species=tuple(MOL_PER_L))
    carbon = closures[Element.CARBON]
    assert (carbon.coverage, carbon.missing_terms) == (Coverage.PARTIAL, ("carbon_dioxide",))
    assert carbon.totals.closure == pytest.approx(1 - 1.582 / 4.08)
    assert closures[Element.ELECTRONS].missing_terms == ("oxygen",)
    assert closures[Element.NITROGEN].coverage is Coverage.COMPLETE


def _medium(**grams):
    record = _fed_batch()
    return replace(
        record,
        charges_g={name: [(0, g)] for name, g in grams.items()},
        sorts={**record.sorts, **dict.fromkeys(grams, SpeciesSort.UNASSAYED)},
    )


def test_yeast_extract_in_the_batch_medium_counts_its_carbon_in_with_its_share():
    entries = _entries(*FED_BATCH)
    measured = ElementFractions({"C": 0.40, "N": 0.11})
    closures = _closures(
        _medium(yeast_extract=2.0),
        entries | {"yeast_extract": ClosureEntry(measured, UsedByCells.YES)},
    )
    carbon, yeast = closures[Element.CARBON], 2.0 * 0.40 / 12.011
    assert carbon.totals.in_mol == pytest.approx(4.22 + yeast)
    assert carbon.unassayed_share == pytest.approx(0.015538, abs=SIX_PLACES)
    assert (carbon.terms["yeast_extract"].start_mol, carbon.terms["yeast_extract"].end_mol) == (
        pytest.approx(yeast),
        0,
    )
    assert closures[Element.NITROGEN].totals.in_mol == pytest.approx(0.524 + 2.0 * 0.11 / 14.007)
    assert closures[Element.ELECTRONS].not_counted == {"yeast_extract": 2.0}
    assert closures[Element.ELECTRONS].totals.in_mol == pytest.approx(16.884)
    printed = ElementFractions({"N": 0.11})
    carbon = _closures(
        _medium(yeast_extract=2.0),
        entries | {"yeast_extract": ClosureEntry(printed, UsedByCells.YES)},
    )
    assert carbon[Element.CARBON].not_counted == {"yeast_extract": 2.0}
    assert carbon[Element.CARBON].totals.closure == pytest.approx(1)


def test_an_ingredient_the_cells_may_not_use_is_left_out_and_the_closure_shown_both_ways():
    grams = {"mops": _g("mops", 0.04), "citrate": _g("citrate", 0.0002), "edta": _g("edta", 0.0001)}
    uses = {"mops": UsedByCells.NO, "citrate": UsedByCells.NOT_KNOWN, "edta": "no"}
    entries = _entries(*FED_BATCH) | {
        name: ClosureEntry(FORMULAS[name], use) for name, use in uses.items()
    }
    carbon = _value(_close(_medium(**grams), entries, Element.CARBON, gap=4))
    totals = carbon.totals
    assert (totals.in_mol, totals.closure, totals.left_out_mol) == pytest.approx((4.22, 1, 0.2822))
    assert totals.closure_if_used == pytest.approx(4.08 / 4.3622)
    assert totals.unaccounted_if_used_mol == pytest.approx(0.2822)
    assert [(line.species, line.mass_g) for line in carbon.left_out] == [(("mops",), grams["mops"])]
    assert carbon.left_out[0].share_of_in == pytest.approx(0.28 / 4.22)
    minor = carbon.minor_ingredients
    assert (minor.species, minor.mass_g) == (
        ("citrate", "edta"),
        pytest.approx(grams["citrate"] + grams["edta"]),
    )
    assert (minor.amount_mol, minor.share_of_in) == pytest.approx((0.0022, 0.0022 / 4.22))
    assert carbon.unassayed_share == 0
    assert "mops" not in carbon.terms


def test_a_closure_whose_species_bring_no_carbon_in_is_refused():
    record = ReactorRecord(
        volume=LITRE, concentrations_g_per_l={"ethanol": Series([0, 10], [0.0, 5.0])}
    )
    assert _close(record, ("ethanol",), Element.CARBON, absent={"carbon_dioxide"}) == Refusal(
        RefusalReason.NON_POSITIVE_INPUT
    )


def test_contradictory_closure_requests_are_the_callers_defect():
    record = _medium(mops=1.0)
    entries = _entries(*FED_BATCH)
    mops = ClosureEntry(FORMULAS["mops"], UsedByCells.NO)
    for species, element, absent, reason in (
        (entries | {"mops": mops}, Element.CARBON, {"carbon_dioxide"}, "declared absent"),
        (entries | {"mops": ClosureEntry(FORMULAS["mops"])}, Element.CARBON, (), "unassayed.*mops"),
        (
            entries | {"mops": mops, "oxygen": ClosureEntry(ElementFractions({"O": 1.0}))},
            Element.ELECTRONS,
            (),
            "oxygen.*formula",
        ),
    ):
        with pytest.raises(ValueError, match=reason):
            _close(record, species, element, absent=absent, gap=4)
    inlet = replace(record, delivered_g={**record.delivered_g, "carbon_dioxide": [(0, 1.0)]})
    with pytest.raises(ValueError, match="net of the inlet"):
        _close(inlet, entries, Element.CARBON, absent=(), gap=4)
    with pytest.raises(ValueError, match="sometimes.*UsedByCells"):
        ClosureEntry(FORMULAS["mops"], "sometimes")
