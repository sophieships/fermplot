"""The seeded species rows agree with their structure records and add up to their parts."""

import csv
from collections import Counter

import pytest

from app.core.composition import Formula, element_mass_fraction, molar_mass, species_fraction
from app.db.seeds.species_rows import SEED, SeedRow, seed_rows
from app.models.domain import Species
from app.services.species_rules import (
    CatalogView,
    accept,
    check_species,
    composition,
    fold,
    row_names,
)

ROWS = seed_rows()
BY_CODE = {str(row.fields["code"]): row for row in ROWS}
OWNERS: dict[str, set[str]] = {}
for _row in ROWS:
    for _name in row_names(Species(**_row.fields)):
        OWNERS.setdefault(fold(_name), set()).add(str(_row.fields["code"]))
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

    assert molar_mass(_formula(code)) == pytest.approx(float(printed), abs=0.05 + printed_unit / 2)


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
    assert {name: codes for name, codes in OWNERS.items() if len(codes) > 1} == {}


def test_every_stored_formula_reads_with_its_stored_kind():
    unread = [
        _code(row)
        for row in ROWS
        if row.fields["formula"] is not None and composition(Species(**row.fields)) is None
    ]

    assert unread == []


def test_every_row_passes_the_catalog_rules_against_the_rows_seeded_before_it():
    view = CatalogView()
    placed: set[str] = set()
    pending = list(ROWS)
    while pending:
        ready = [row for row in pending if all(code in placed for code, _ in row.parts)]
        assert ready, sorted(_code(row) for row in pending)
        for row in ready:
            species = Species(**row.fields, current_version=1)
            check_species(view, species, row.parts, new=True)
            accept(view, species, row.parts)
            placed.add(_code(row))
        pending = [row for row in pending if _code(row) not in placed]


def test_an_element_fraction_is_a_cited_share_of_a_row_with_no_formula():
    with_fractions = [
        row.fields
        for row in ROWS
        if row.fields["carbon_fraction"] is not None or row.fields["nitrogen_fraction"] is not None
    ]

    assert with_fractions
    for fields in with_fractions:
        assert fields["formula"] is None, fields["code"]
        assert "https://" in str(fields["fraction_source"]), fields["code"]
        for share in (fields["carbon_fraction"], fields["nitrogen_fraction"]):
            if share is not None:
                assert isinstance(share, float) and 0 <= share <= 1, fields["code"]
    assert [
        row.fields["code"]
        for row in ROWS
        if row.fields["fraction_source"] is not None
        and row.fields["carbon_fraction"] is None
        and row.fields["nitrogen_fraction"] is None
    ] == []


@pytest.mark.parametrize(
    "name", ["Hygromycin B", "G418 sulfate", "Nystatin", "Nourseothricin sulfate"]
)
def test_a_selection_drug_resolves_to_one_row(name):
    assert len(OWNERS[fold(name)]) == 1


def test_nourseothricin_sulfate_resolves_to_a_row_with_no_formula():
    (code,) = OWNERS[fold("Nourseothricin sulfate")]

    assert BY_CODE[code].fields["formula"] is None
