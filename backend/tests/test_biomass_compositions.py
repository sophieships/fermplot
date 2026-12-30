import csv
import re

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.db.seeds.biomass_compositions import SEED, load_biomass_compositions
from app.models.organisms import Organism

REFERENCE = {
    "species_code": "biomass",
    "organism_code": "escherichia_coli",
    "conditions": "Glucose-limited chemostat",
    "elements_supported": "carbon; electrons",
    "oxygen_basis": "measured",
    "ash_basis": "measured",
    "authors": "Researcher A",
    "year": "2024",
    "title": "A biomass composition",
    "doi": "10.1000/example",
    "url": "",
    "locator": "Table 2",
}


def _write(tmp_path, *rows):
    path = tmp_path / "biomass_compositions.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(REFERENCE))
        writer.writeheader()
        writer.writerows(rows)
    return path


@pytest.mark.parametrize(
    "column",
    [
        "species_code",
        "organism_code",
        "conditions",
        "elements_supported",
        "oxygen_basis",
        "ash_basis",
        "authors",
        "year",
        "title",
        "locator",
    ],
)
def test_missing_reference_field_identifies_the_cell(tmp_path, column):
    path = _write(tmp_path, {**REFERENCE, column: ""})

    with pytest.raises(ValueError, match=rf"Row 2: {column} .*got ''"):
        load_biomass_compositions(path)


def test_missing_doi_and_url_identifies_the_cells(tmp_path):
    path = _write(tmp_path, {**REFERENCE, "doi": ""})

    with pytest.raises(ValueError, match=r"Row 2: doi or url .*got '' and ''"):
        load_biomass_compositions(path)


def test_a_duplicate_species_code_refuses_the_complete_file(tmp_path):
    path = _write(tmp_path, REFERENCE, {**REFERENCE, "doi": "10.1000/other"})

    with pytest.raises(ValueError, match=r"Row 3: duplicate species_code, got 'biomass'"):
        load_biomass_compositions(path)


@pytest.mark.parametrize(
    ("column", "value", "invalid"),
    [
        ("elements_supported", "carbon; phosphorus", "phosphorus"),
        ("oxygen_basis", "assumed", "assumed"),
        ("ash_basis", "estimated", "estimated"),
    ],
)
def test_unknown_basis_or_element_identifies_the_cell(tmp_path, column, value, invalid):
    path = _write(tmp_path, {**REFERENCE, column: value})

    with pytest.raises(ValueError, match=rf"Row 2: {column} .*got '{invalid}'"):
        load_biomass_compositions(path)


@pytest.mark.parametrize("code", ["amino_acids", "dinitrogen"])
def test_electrons_require_a_formula_with_oxygen(tmp_path, code):
    path = _write(tmp_path, {**REFERENCE, "species_code": code, "ash_basis": "not given"})

    with pytest.raises(ValueError, match=rf"Row 2: elements_supported .*'{code}'.*got 'electrons'"):
        load_biomass_compositions(path)


@pytest.mark.parametrize(
    ("code", "basis"), [("biomass", "not given"), ("glucose", "measured"), ("glucose", "residual")]
)
def test_ash_basis_agrees_with_the_seed_ash_fraction(tmp_path, code, basis):
    path = _write(tmp_path, {**REFERENCE, "species_code": code, "ash_basis": basis})

    with pytest.raises(ValueError, match=rf"Row 2: ash_basis .*'{code}'.*got '{re.escape(basis)}'"):
        load_biomass_compositions(path)


def test_species_code_must_name_a_seed_row(tmp_path):
    path = _write(tmp_path, {**REFERENCE, "species_code": "unknown_species"})

    with pytest.raises(ValueError, match=r"Row 2: species_code .*got 'unknown_species'"):
        load_biomass_compositions(path)


def test_a_title_whose_quote_never_closes_refuses_the_complete_file(tmp_path):
    path = _write(tmp_path, {**REFERENCE, "title": "OPENED"}, REFERENCE)
    path.write_text(path.read_text().replace("OPENED", '"OPENED'))

    with pytest.raises(ValueError, match=r"row 2 has a quoted cell that never closes"):
        load_biomass_compositions(path)


def test_a_multiline_title_with_escaped_quotes_loads(tmp_path):
    title = 'A "biomass"\ncomposition'

    citations = load_biomass_compositions(_write(tmp_path, {**REFERENCE, "title": title}))

    assert citations["biomass"].title == title


def test_committed_references_load():
    assert len(load_biomass_compositions(SEED)) == 10


@pytest.mark.integration
def test_the_references_name_catalog_organisms(requires_postgres):
    references = load_biomass_compositions(SEED)

    with SessionLocal() as db:
        organisms = set(db.scalars(select(Organism.code)))

    assert {row.organism_code for row in references.values()} - organisms == set()
