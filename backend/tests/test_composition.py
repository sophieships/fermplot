"""Composition read from formulas, checked against hand arithmetic and PubChem.

Expected molar masses are summed by hand from the CIAAW 2024 abridged standard atomic
weights, or are PubChem's MolecularWeight for the compound identifier given. Expected
degrees of reduction are 4C + H - 2O - 3N + 5P + 6S - charge, counted by hand.
"""

import pytest

from app.core.composition import (
    ElementFractions,
    FormulaError,
    FormulaKind,
    degree_of_reduction,
    electrons_per_gram,
    element_mass_fraction,
    element_moles_per_gram,
    mass_from_amount,
    molar_mass,
    read_formula,
    species_fraction,
    yield_ceiling_g_per_g,
)

MOLECULAR = FormulaKind.MOLECULAR
EMPIRICAL = FormulaKind.EMPIRICAL
EXACT = 1e-9


def _molecular(text, charge=0):
    return read_formula(text, MOLECULAR, charge=charge)


def _empirical(text, ash_fraction=0.0):
    return read_formula(text, EMPIRICAL, ash_fraction=ash_fraction)


ORACLES = [
    ("glucose", "C6H12O6", MOLECULAR, 0, 180.156, 24),
    ("ethanol", "C2H6O", MOLECULAR, 0, 46.069, 12),
    ("acetate", "C2H3O2", MOLECULAR, -1, 59.044, 8),
    ("glutamate", "C5H7NO4", MOLECULAR, -2, 145.114, 18),
    ("ammonium", "NH4", MOLECULAR, 1, 18.039, 0),
    ("ammonia", "NH3", MOLECULAR, 0, 17.031, 0),
    ("carbon dioxide", "CO2", MOLECULAR, 0, 44.009, 0),
    ("water", "H2O", MOLECULAR, 0, 18.015, 0),
    ("oxygen", "O2", MOLECULAR, 0, 31.998, -4),
    ("biomass", "CH1.8O0.5N0.2", EMPIRICAL, 0, 24.6263, 4.2),
    ("E. coli biomass", "CH1.57O0.38N0.26P0.02S0.01", EMPIRICAL, 0, 24.25508, 4.19),
]


@pytest.mark.reference
@pytest.mark.parametrize(
    ("text", "kind", "charge", "grams_per_mole", "electrons_per_mole"),
    [row[1:] for row in ORACLES],
    ids=[row[0] for row in ORACLES],
)
def test_oracle_species_have_their_textbook_molar_mass_and_degree_of_reduction(
    text, kind, charge, grams_per_mole, electrons_per_mole
):
    formula = read_formula(text, kind, charge=charge)

    assert molar_mass(formula) == pytest.approx(grams_per_mole, abs=EXACT)
    assert degree_of_reduction(formula) == pytest.approx(electrons_per_mole, abs=EXACT)
    assert electrons_per_gram(formula) == pytest.approx(
        electrons_per_mole / grams_per_mole, abs=EXACT
    )


@pytest.mark.reference
def test_the_electron_balance_caps_ethanol_on_glucose_at_two_moles_per_mole():
    ceiling = yield_ceiling_g_per_g(_molecular("C2H6O"), _molecular("C6H12O6"))

    assert ceiling == pytest.approx(2 * 46.069 / 180.156, abs=EXACT)
    assert ceiling == pytest.approx(0.5114, abs=5e-5)


def test_ash_dilutes_biomass_per_gram_and_leaves_it_per_carbon_mole():
    bare = _empirical("CH1.8O0.5N0.2")
    ashed = _empirical("CH1.8O0.5N0.2", ash_fraction=0.05)

    assert molar_mass(ashed) == pytest.approx(24.6263 / 0.95, abs=EXACT)
    assert degree_of_reduction(ashed) == pytest.approx(4.2, abs=EXACT)
    assert electrons_per_gram(ashed) == pytest.approx(4.2 / (24.6263 / 0.95), abs=EXACT)
    assert element_mass_fraction(bare, "C") == pytest.approx(12.011 / 24.6263, abs=EXACT)
    assert element_mass_fraction(ashed, "C") == pytest.approx(0.95 * 12.011 / 24.6263, abs=EXACT)
    assert element_moles_per_gram(ashed, "N") == pytest.approx(0.2 * 0.95 / 24.6263, abs=EXACT)


def test_five_grams_of_ash_per_hundred_of_ash_free_cells_gives_the_workshop_carbon_mole():
    biomass = _empirical("CH1.57O0.38N0.26P0.02S0.01", ash_fraction=0.05 / 1.05)

    assert molar_mass(biomass) == pytest.approx(24.25508 * 1.05, abs=EXACT)
    assert molar_mass(biomass) == pytest.approx(25.47, abs=5e-3)


def test_hydrate_and_salt_masses_count_every_part():
    heptahydrate = _molecular("MgSO4·7H2O")

    assert molar_mass(heptahydrate) == pytest.approx(246.47, abs=5e-3)
    assert molar_mass(_molecular("CaCl2·2H2O")) == pytest.approx(147.008, abs=EXACT)
    assert molar_mass(_molecular("Na2HPO4·12H2O")) == pytest.approx(358.138, abs=EXACT)
    assert molar_mass(_molecular("FeSO4·7H2O")) == pytest.approx(278.006, abs=EXACT)


@pytest.mark.parametrize(
    "text", ["KH2PO4", "MgSO4·7H2O", "(NH4)2SO4", "CaCl2·2H2O", "NaCl", "Na2HPO4·12H2O"]
)
def test_salts_of_fixed_valence_ions_carry_no_electrons(text):
    assert degree_of_reduction(_molecular(text)) == pytest.approx(0, abs=EXACT)


@pytest.mark.parametrize("text", ["FeSO4·7H2O", "MnSO4·H2O", "CuSO4·5H2O", "ZnSO4·7H2O"])
def test_a_formula_with_an_element_of_no_fixed_valence_has_no_electron_content(text):
    formula = _molecular(text)

    assert degree_of_reduction(formula) is None
    assert electrons_per_gram(formula) is None
    assert yield_ceiling_g_per_g(formula, _molecular("C6H12O6")) is None


def test_glucose_monohydrate_is_nine_tenths_glucose():
    fraction = species_fraction(_molecular("C6H12O6·H2O"), _molecular("C6H12O6"), 1)

    assert fraction == pytest.approx(180.156 / 198.171, abs=EXACT)
    assert fraction == pytest.approx(0.909, abs=5e-4)


def test_ammonium_sulfate_gives_two_ammonium_and_a_fifth_of_its_mass_as_nitrogen():
    salt = _molecular("(NH4)2SO4")

    assert species_fraction(salt, _molecular("NH4", charge=1), 2) == pytest.approx(
        2 * 18.039 / 132.134, abs=EXACT
    )
    assert element_mass_fraction(salt, "N") == pytest.approx(2 * 14.007 / 132.134, abs=EXACT)
    assert element_mass_fraction(salt, "N") == pytest.approx(0.212, abs=5e-4)
    assert element_moles_per_gram(salt, "N") == pytest.approx(2 / 132.134, abs=EXACT)


def test_an_ingredient_that_takes_up_a_proton_gives_more_than_its_own_mass():
    fraction = species_fraction(_molecular("NH3"), _molecular("NH4", charge=1), 1)

    assert fraction == pytest.approx(18.039 / 17.031, abs=EXACT)


@pytest.mark.parametrize(
    ("ingredient", "species", "moles", "reason"),
    [
        ("(NH4)2SO4", "NH4", 3, "which holds 2"),
        ("C6H12O6·H2O", "C6H12O6", 2, "which holds 6"),
        ("C6H12O6", "C6H12O6", 0, "above zero"),
        ("C6H12O6", "C6H12O6", -1, "above zero"),
    ],
)
def test_an_ingredient_gives_a_positive_amount_within_the_elements_it_holds(
    ingredient, species, moles, reason
):
    ingredient_formula, species_formula = _molecular(ingredient), _molecular(species)
    with pytest.raises(ValueError, match=reason):
        species_fraction(ingredient_formula, species_formula, moles)


def test_mass_from_amount_weighs_moles_by_the_formula():
    assert mass_from_amount(_molecular("C6H12O6"), 0.5) == pytest.approx(90.078, abs=EXACT)
    assert mass_from_amount(_molecular("CO2"), 2) == pytest.approx(88.018, abs=EXACT)
    assert mass_from_amount(_empirical("CH1.8O0.5N0.2", 0.05), 1) == pytest.approx(
        24.6263 / 0.95, abs=EXACT
    )


def test_element_fractions_answer_carbon_and_nitrogen_and_no_electrons():
    yeast_extract = ElementFractions({"C": 0.38, "N": 0.105})

    assert element_mass_fraction(yeast_extract, "C") == 0.38
    assert element_mass_fraction(yeast_extract, "N") == 0.105
    assert element_moles_per_gram(yeast_extract, "N") == pytest.approx(0.105 / 14.007, abs=EXACT)
    assert element_mass_fraction(yeast_extract, "P") is None
    assert degree_of_reduction(yeast_extract) is None
    assert electrons_per_gram(yeast_extract) is None
    assert yield_ceiling_g_per_g(_molecular("C2H6O"), yeast_extract) is None


def test_a_certificate_with_nitrogen_only_leaves_carbon_not_available():
    peptone = ElementFractions({"N": 0.14})

    assert element_mass_fraction(peptone, "C") is None
    assert element_moles_per_gram(peptone, "C") is None


@pytest.mark.parametrize(
    ("fractions", "reason"),
    [
        ({"N": 1.2}, "N fraction.*outside"),
        ({"N": -0.1}, "N fraction.*outside"),
        ({"C": 0.6, "N": 0.5}, "fractions sum"),
        ({"Xx": 0.1}, "Xx.*not an element"),
    ],
)
def test_element_fractions_outside_one_gram_per_gram_are_refused(fractions, reason):
    with pytest.raises(ValueError, match=reason):
        ElementFractions(fractions)


@pytest.mark.parametrize(("product", "substrate"), [("CO2", "C6H12O6"), ("C6H12O6", "CO2")])
def test_the_electron_balance_sets_no_ceiling_when_either_side_is_not_reduced(product, substrate):
    assert yield_ceiling_g_per_g(_molecular(product), _molecular(substrate)) is None


ACCEPTED = [
    ("C6H12O6", {"C": 6, "H": 12, "O": 6}),
    ("C6H12O6·H2O", {"C": 6, "H": 14, "O": 7}),
    ("C6H12O6.H2O", {"C": 6, "H": 14, "O": 7}),
    ("(NH4)2SO4", {"N": 2, "H": 8, "S": 1, "O": 4}),
    ("MgSO4·7H2O", {"Mg": 1, "S": 1, "O": 11, "H": 14}),
    ("MgSO4.7H2O", {"Mg": 1, "S": 1, "O": 11, "H": 14}),
    ("MgSO4*7H2O", {"Mg": 1, "S": 1, "O": 11, "H": 14}),
    ("KH2PO4", {"K": 1, "H": 2, "P": 1, "O": 4}),
    ("Na2HPO4·12H2O", {"Na": 2, "H": 25, "P": 1, "O": 16}),
    ("FeSO4·7H2O", {"Fe": 1, "S": 1, "O": 11, "H": 14}),
    ("CaCl2·2H2O", {"Ca": 1, "Cl": 2, "H": 4, "O": 2}),
    ("CaCl2.2H2O", {"Ca": 1, "Cl": 2, "H": 4, "O": 2}),
    ("Ca(H2PO4)2·H2O", {"Ca": 1, "H": 6, "P": 2, "O": 9}),
    ("C3H8O3", {"C": 3, "H": 8, "O": 3}),
    ("CH4O", {"C": 1, "H": 4, "O": 1}),
    ("H3PO4", {"H": 3, "P": 1, "O": 4}),
    ("NH4OH", {"N": 1, "H": 5, "O": 1}),
    ("C4H10O2", {"C": 4, "H": 10, "O": 2}),
    ("NH4", {"N": 1, "H": 4}),
    ("C2H3O2", {"C": 2, "H": 3, "O": 2}),
    ("NaOH", {"Na": 1, "O": 1, "H": 1}),
    ("HCl", {"H": 1, "Cl": 1}),
    ("CO", {"C": 1, "O": 1}),
    ("Co", {"Co": 1}),
]


@pytest.mark.parametrize(("text", "elements"), ACCEPTED, ids=[row[0] for row in ACCEPTED])
def test_a_molecular_formula_reads_every_part_and_group(text, elements):
    assert dict(_molecular(text).elements) == elements


def test_an_empirical_formula_reads_decimal_counts():
    assert dict(_empirical("CH1.8O0.5N0.2").elements) == {"C": 1, "H": 1.8, "O": 0.5, "N": 0.2}


def test_a_name_spelled_in_element_symbols_reads_as_those_elements():
    assert dict(_molecular("B12").elements) == {"B": 12}


REFUSED_MOLECULAR = [
    ("MgSO4 · 7 H2O", " ", 5),
    ("MgSO4 x 7H2O", " ", 5),
    ("MgSO4•7H2O", "•", 5),
    ("SO4^2-", "^", 3),
    ("SO4-2", "-", 3),
    ("SO4--", "-", 3),
    ("SO4 2-", " ", 3),
    ("[SO4]2-", "[", 0),
    ("SO4_2-", "_", 3),
    ("Fe+3", "+", 2),
    ("Fe3+", "+", 3),
    ("C2H3O2^-", "^", 6),
    ("NH4+", "+", 3),
    ("C2H3O2-", "-", 6),
    ("Na2-EDTA", "-", 3),
    ("IPTG", "T", 2),
    ("Biotin", "o", 2),
    ("Dextrose", "De", 0),
    ("Methanol", "Me", 0),
    ("KAN", "A", 1),
    ("GLY", "G", 0),
    ("CH1.8O0.5N0.2", "0", 6),
    ("CaSO4·0.5H2O", "0", 6),
    ("", "", 0),
    ("MgSO4·", "·", 5),
    ("·H2O", "·", 0),
    ("MgSO4··7H2O", "·", 6),
    ("MgSO4·7", "7", 6),
    ("(NH4", "(", 0),
    ("NH4)2", ")", 3),
    ("()", "()", 0),
    ("Ca(OH·H2O)2", "·", 5),
    ("H0", "0", 1),
    ("Tc", "Tc", 0),
    ("H₂O", "₂", 1),
]

REFUSED_EMPIRICAL = [
    ("MgSO4.7H2O", "O", 9),
    ("C6H12O6", "C6", 0),
    ("CaCl2.2H2O", "CaCl2.2H2O", 0),
    ("C(H2O)", "(", 1),
    ("CH1.8O0.5N0.2+", "+", 13),
    ("CH1.8·H2O", "·", 5),
    ("CH1.O0.5", ".", 3),
    ("CH0N0.2", "0", 2),
    ("", "", 0),
]


@pytest.mark.parametrize(
    ("kind", "text", "token", "position"),
    [(MOLECULAR, *row) for row in REFUSED_MOLECULAR]
    + [(EMPIRICAL, *row) for row in REFUSED_EMPIRICAL],
    ids=[f"molecular {row[0]!r}" for row in REFUSED_MOLECULAR]
    + [f"empirical {row[0]!r}" for row in REFUSED_EMPIRICAL],
)
def test_a_formula_the_module_cannot_read_names_the_token_and_where_it_is(
    kind, text, token, position
):
    with pytest.raises(FormulaError) as caught:
        read_formula(text, kind)

    assert isinstance(caught.value, ValueError)
    assert caught.value.code == "formula_invalid"
    assert caught.value.context["formula"] == text
    assert (caught.value.context["token"], caught.value.context["position"]) == (token, position)
    assert str(caught.value.context["reason"]) in str(caught.value)


@pytest.mark.parametrize(
    ("kind", "ash_fraction", "reason"),
    [
        (MOLECULAR, 0.05, "empirical formula"),
        (EMPIRICAL, 1.0, "ash fraction.*outside"),
        (EMPIRICAL, -0.01, "ash fraction.*outside"),
    ],
)
def test_an_ash_fraction_is_a_share_of_dry_mass_on_an_empirical_formula(kind, ash_fraction, reason):
    with pytest.raises(ValueError, match=reason):
        read_formula(
            "CH1.8O0.5N0.2" if kind is EMPIRICAL else "C6H12O6", kind, ash_fraction=ash_fraction
        )


def test_an_element_query_names_an_element():
    formula = _molecular("C6H12O6")
    with pytest.raises(ValueError, match="Glc.*not an element"):
        element_mass_fraction(formula, "Glc")


PUBCHEM = [
    ("C6H12O6", 5793, 180.16),
    ("C6H12O6·H2O", 22814120, 198.17),
    ("C3H8O3", 753, 92.09),
    ("(NH4)2SO4", 6097028, 132.14),
    ("NH3", 222, 17.031),
    ("NH4OH", 14923, 35.046),
    ("NH4", 223, 18.039),
    ("KH2PO4", 516951, 136.086),
    ("MgSO4·7H2O", 24843, 246.48),
    ("C6H8O7·H2O", 22230, 210.14),
    ("C12H17ClN4OS·HCl", 6202, 337.3),
    ("C10H16N2O3S", 171548, 244.31),
    ("C18H36N4O11·H2SO4", 441374, 582.6),
    ("C9H18O5S", 656894, 238.30),
    ("C10H14N2Na2O8·2H2O", 636371, 372.24),
    ("CH4O", 887, 32.042),
    ("NaOH", 14798, 39.997),
    ("H3PO4", 1004, 97.995),
    ("C5H10N2O3", 5961, 146.14),
    ("NaHCO3", 516892, 84.007),
    ("C4H10O2", 8064, 90.12),
    ("C12H22O11·H2O", 104938, 360.31),
]


@pytest.mark.parametrize(
    ("text", "cid", "pubchem_grams_per_mole"), PUBCHEM, ids=[f"CID {row[1]}" for row in PUBCHEM]
)
def test_molar_mass_agrees_with_pubchem(text, cid, pubchem_grams_per_mole):
    assert molar_mass(_molecular(text)) == pytest.approx(pubchem_grams_per_mole, abs=0.04)
