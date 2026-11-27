"""The seeded species rows agree with their structure records and add up to their parts."""

import csv
from collections import Counter

import pytest

from app.core.composition import Formula, element_mass_fraction, molar_mass, species_fraction
from app.db.seeds.species import SEED, SeedRow, seed_rows
from app.models.domain import Species
from app.services.species_rules import composition

ROWS = seed_rows()
BY_CODE = {str(row.fields["code"]): row for row in ROWS}
with SEED.open(newline="", encoding="utf-8") as _handle:
    PRINTED = {
        row["code"]: row["record_molar_mass"]
        for row in csv.DictReader(_handle)
        if row["record_molar_mass"]
    }
WITH_PARTS = [row for row in ROWS if row.parts]


def _code(row: SeedRow) -> str:
    return str(row.fields["code"])


def _formula(code: str) -> Formula:
    formula = composition(Species(**BY_CODE[code].fields))
    assert formula is not None, code
    return formula


@pytest.mark.parametrize(("code", "printed"), sorted(PRINTED.items()), ids=sorted(PRINTED))
def test_a_compound_weighs_what_its_structure_record_prints(code, printed):
    printed_unit = 10 ** -len(printed.partition(".")[2])

    assert molar_mass(_formula(code)) == pytest.approx(
        float(printed), abs=0.05 + printed_unit / 2
    )


@pytest.mark.parametrize("row", WITH_PARTS, ids=_code)
def test_the_parts_a_row_gives_have_formulas_and_add_up_to_it(row):
    whole = _formula(_code(row))
    parts = [(_formula(code), moles) for code, moles in row.parts]
    elements = Counter()
    for part, moles in parts:
        for element, count in part.elements.items():
            elements[element] += count * moles

    assert sum(species_fraction(whole, part, moles) for part, moles in parts) == pytest.approx(1)
    assert sum(part.charge * moles for part, moles in parts) == whole.charge
    assert elements == pytest.approx(dict(whole.elements))


def test_nitrogen_is_the_element_and_dinitrogen_the_gas():
    assert molar_mass(_formula("nitrogen")) == pytest.approx(14.007, abs=5e-4)
    assert molar_mass(_formula("dinitrogen")) == pytest.approx(28.014, abs=5e-4)


def test_biomass_is_the_default_empirical_formula_with_its_ash_share_of_dry_mass():
    biomass = _formula("biomass")

    assert biomass.ash_fraction == pytest.approx(0.05 / 1.05)
    assert molar_mass(biomass) == pytest.approx(25.858, abs=5e-4)
    assert element_mass_fraction(biomass, "C") == pytest.approx(0.4645, abs=5e-5)


def test_no_two_rows_answer_to_one_name():
    owners: dict[str, set[str]] = {}
    for row in ROWS:
        names = [row.fields["code"], row.fields["name"]]
        names.extend(Species(**row.fields).alternative_names)
        for name in names:
            owners.setdefault(str(name).strip().lower(), set()).add(_code(row))

    assert {name: codes for name, codes in owners.items() if len(codes) > 1} == {}
