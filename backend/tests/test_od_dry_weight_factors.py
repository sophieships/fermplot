import csv

import pytest

from app.db.seeds.od_dry_weight_factors import SEED, load_dry_weight_factors

REFERENCE = {
    "organism_code": "escherichia_coli",
    "strain": "K-12",
    "factor_min_g_per_l_per_od": "0.30",
    "factor_max_g_per_l_per_od": "0.35",
    "value_as_printed": "0.30–0.35",
    "unit_as_printed": "g/L per unit",
    "wavelength_nm": "600",
    "instrument": "Photometer A",
    "path_length": "",
    "growth_conditions": "",
    "authors": "Researcher A",
    "year": "2024",
    "title": "A dry weight measurement",
    "journal": "",
    "doi": "10.1000/example",
    "url": "https://example.com/paper",
    "locator": "Table 2",
}


def _write(tmp_path, *rows):
    path = tmp_path / "factors.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(REFERENCE))
        writer.writeheader()
        writer.writerows(rows)
    return path


@pytest.mark.parametrize("column", ["authors", "year", "title", "locator"])
def test_missing_citation_field_identifies_the_cell(tmp_path, column):
    path = _write(tmp_path, {**REFERENCE, column: ""})

    with pytest.raises(ValueError, match=rf"Row 2: {column} .*got ''"):
        load_dry_weight_factors(path)


def test_missing_doi_and_url_identifies_the_cells(tmp_path):
    path = _write(tmp_path, {**REFERENCE, "doi": "", "url": ""})

    with pytest.raises(ValueError, match=r"Row 2: doi or url .*got '' and ''"):
        load_dry_weight_factors(path)


@pytest.mark.parametrize("value", ["0", "-0.31", "inf", "nan", "text"])
def test_invalid_factor_identifies_the_cell(tmp_path, value):
    path = _write(tmp_path, {**REFERENCE, "factor_min_g_per_l_per_od": value})

    with pytest.raises(ValueError, match=rf"Row 2: factor_min_g_per_l_per_od .*got '{value}'"):
        load_dry_weight_factors(path)


def test_maximum_below_minimum_identifies_the_cell(tmp_path):
    path = _write(tmp_path, {**REFERENCE, "factor_max_g_per_l_per_od": "0.29"})

    with pytest.raises(ValueError, match=r"Row 2: factor_max_g_per_l_per_od .*got '0.29'"):
        load_dry_weight_factors(path)


@pytest.mark.parametrize(
    ("changes", "duplicate"), [({}, "doi '10.1000/example'"), ({"doi": ""}, "url 'https://")]
)
def test_duplicate_reference_identifies_the_source(tmp_path, changes, duplicate):
    path = _write(tmp_path, REFERENCE, {**REFERENCE, **changes})

    with pytest.raises(ValueError, match=rf"Row 3: duplicate {duplicate}"):
        load_dry_weight_factors(path)


def test_one_locator_can_hold_factors_for_multiple_strains_and_instruments(tmp_path):
    path = _write(
        tmp_path,
        REFERENCE,
        {**REFERENCE, "strain": "BL21", "factor_min_g_per_l_per_od": "0.28"},
        {**REFERENCE, "instrument": "Photometer B", "factor_min_g_per_l_per_od": "0.32"},
    )

    rows = load_dry_weight_factors(path)

    assert [(row.strain, row.instrument, row.factor_min_g_per_l_per_od) for row in rows] == [
        ("K-12", "Photometer A", 0.30),
        ("BL21", "Photometer A", 0.28),
        ("K-12", "Photometer B", 0.32),
    ]


def test_committed_reference_loads():
    assert load_dry_weight_factors(SEED)


def test_a_title_whose_quote_never_closes_refuses_the_complete_file(tmp_path):
    path = _write(tmp_path, {**REFERENCE, "title": "OPENED"}, REFERENCE)
    path.write_text(path.read_text().replace("OPENED", '"OPENED'))

    with pytest.raises(ValueError, match=r"row 2 has a quoted cell that never closes"):
        load_dry_weight_factors(path)


def test_a_multiline_title_with_escaped_quotes_loads(tmp_path):
    title = 'A "dry weight"\nmeasurement'

    rows = load_dry_weight_factors(_write(tmp_path, {**REFERENCE, "title": title}))

    assert [row.title for row in rows] == [title]
