"""The product's closure arithmetic on the published recovery fixtures of #208 (#133 decision 7b).

Each fixture's printed terms enter ``element_closure_from_terms`` as amounts of the element:
a term printed in grams of carbon is divided by the molar mass of carbon, and a rate counts
as the amount of one hour. Every expected number is the issue's hand calculation from the
printed inputs.
"""

import pytest

from app.core.composition import FormulaKind, molar_mass, read_formula
from app.services.reactor_elements import ClosureTotals, ElementTerms, element_closure_from_terms
from app.services.reactor_refusals import Refusal
from tests.published_closure_fixtures import ClosureFixture, ElementTerm, closure_fixture

EXACT = 1e-9
CARBON_G_PER_MOL = molar_mass(read_formula("C", FormulaKind.MOLECULAR))
_GOING_IN = {"start": "start_mol", "delivered": "delivered_mol", "carbon_dioxide": "delivered_mol"}
_STAYED_AND_LEFT = {"accumulated": "end_mol", "withdrawn": "withdrawn_mol"}


def _moles(entry: ElementTerm, shift: int) -> float:
    amount = (entry.amount + shift * entry.half_digit) * entry.coefficient
    return float(amount) / CARBON_G_PER_MOL if entry.unit == "g C" else float(amount)


def _closure(
    fixture: ClosureFixture, element: str, carbon_dioxide: str | None = None, shift: int = 0
) -> ClosureTotals:
    """Return the product's closure of the fixture's terms for one printed recovery.

    ``shift`` moves every term by half of its last printed digit: +1 raises what went in
    and lowers what stayed and left, -1 the reverse.
    """
    recovery = next(
        recovery
        for recovery in fixture.recoveries
        if recovery.element == element
        and carbon_dioxide in (None, recovery.convention.carbon_dioxide)
    )
    roles = {term.name: term.role for term in fixture.terms}
    grouped = fixture.grouped(recovery)
    zero = dict.fromkeys(
        ("start_mol", "end_mol", "delivered_mol", "withdrawn_mol", "removed_mol"), 0.0
    )
    terms = {
        entry.name: ElementTerms(**{**zero, _GOING_IN[roles[entry.name]]: _moles(entry, shift)})
        for entry in grouped.going_in
    }
    for entry in grouped.stayed_and_left:
        field = _STAYED_AND_LEFT.get(roles[entry.name], "removed_mol")
        terms[entry.name] = ElementTerms(**{**zero, field: _moles(entry, -shift)})
    uptake = sum(float(e.amount - shift * e.half_digit) for e in grouped.oxygen if e.coefficient)
    totals = element_closure_from_terms(terms, net_oxygen_uptake_mol=uptake)
    assert not isinstance(totals, Refusal), totals
    return totals


def _printed(fixture: ClosureFixture, element: str) -> float:
    (recovery,) = (recovery for recovery in fixture.recoveries if recovery.element == element)
    return float(recovery.ratio)


ARITHMETIC = [
    ("stone_1994_ferm08", "carbon", 308.4 / 290.6, 1.05948, 1.06303),
    ("stone_1994_ferm09", "carbon", 1.0, 0.99831, 1.00169),
    ("stone_1994_ferm13", "carbon", 312.6 / 344.4, 0.90628, 0.90905),
    ("hakkaart_2020_ph3_ammonium_chemostat", "nitrogen", (0.007 + 0.073) / 0.079, 0.99371, 1.03185),
    (
        "hakkaart_2020_ph3_ammonium_retentostat",
        "nitrogen",
        (0.0022 + 0.0014) / 0.0034,
        1.01449,
        1.10448,
    ),
    ("taymaz_nikerel_2009_4l", "carbon", (123.8 + 97.1) / (6 * 38.3), 0.95958, 0.96296),
    (
        "taymaz_nikerel_2009_4l",
        "electrons",
        (4.2 * 123.8 + 4 * 93.9) / (24 * 38.3),
        0.97257,
        0.97600,
    ),
    ("taymaz_nikerel_2009_0_5l", "carbon", (121.9 + 101.5) / (6 * 39.0), 0.95305, 0.95635),
    (
        "taymaz_nikerel_2009_0_5l",
        "electrons",
        (4.2 * 121.9 + 4 * 96.6) / (24 * 39.0),
        0.95814,
        0.96148,
    ),
    ("quiros_2013_240_16", "carbon", 0.997, 0.9945, 0.9995),
    ("quiros_2013_240_28", "carbon", 0.994, 0.9915, 0.9965),
    ("quiros_2013_280_16", "carbon", 0.998, 0.9955, 1.0005),
    ("quiros_2013_280_28", "carbon", 0.996, 0.9935, 0.9985),
]


@pytest.mark.parametrize(("fixture_id", "element", "exact", "low", "high"), ARITHMETIC)
def test_printed_inputs_give_the_exact_result_and_the_printed_recovery_inside_the_envelope(
    fixture_id, element, exact, low, high
):
    fixture = closure_fixture(fixture_id)

    closure = _closure(fixture, element).closure
    lowest = _closure(fixture, element, shift=1).closure
    highest = _closure(fixture, element, shift=-1).closure

    assert closure == pytest.approx(exact, abs=EXACT)
    assert (lowest, highest) == pytest.approx((low, high), abs=5e-6)
    assert lowest <= _printed(fixture, element) <= highest


@pytest.mark.parametrize(
    ("fixture_id", "unaccounted_g"),
    [("stone_1994_ferm08", -17.8), ("stone_1994_ferm09", 0.0), ("stone_1994_ferm13", 31.8)],
)
def test_grams_of_carbon_enter_as_moles_and_leave_the_printed_remainder(fixture_id, unaccounted_g):
    closure = _closure(closure_fixture(fixture_id), "carbon")

    assert closure.unaccounted_mol * CARBON_G_PER_MOL == pytest.approx(unaccounted_g, abs=EXACT)


def test_kerkhof_sst9_gives_each_convention_its_own_number():
    fixture = closure_fixture("kerkhof_2024_sst9")

    output = _closure(fixture, "carbon", "output")
    netted = _closure(fixture, "carbon", "netted")

    assert (output.in_mol, output.out_mol) == pytest.approx((0.481473, 0.571462), abs=EXACT)
    assert output.closure == pytest.approx(0.571462 / 0.481473, abs=EXACT)
    assert netted.closure == pytest.approx(1.269317675085369, abs=EXACT)


def test_kerkhof_sst29_coverage_case_gives_the_exact_result_of_its_printed_inputs():
    fixture = closure_fixture("kerkhof_2024_sst29")

    carbon = _closure(fixture, "carbon").closure
    electrons = _closure(fixture, "electrons").closure

    assert fixture.use == "coverage"
    assert (carbon, electrons) == pytest.approx((1.42958934151354, 1.556866900098553), abs=EXACT)


def test_a_printed_rate_is_the_amount_of_one_hour_and_needs_no_conversion():
    fixture = closure_fixture("hakkaart_2020_ph3_ammonium_retentostat")

    closure = _closure(fixture, "nitrogen")

    assert (closure.in_mol, closure.accumulated_mol, closure.out_mol) == pytest.approx(
        (0.0034, 0.0014, 0.0022), abs=EXACT
    )
