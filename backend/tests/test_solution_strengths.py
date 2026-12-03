"""Build species strengths from stated recipes and refuse incomplete declarations."""

from collections.abc import Mapping
from fractions import Fraction
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.core.composition import (
    FormulaKind,
    element_mass_fraction,
    molar_mass,
    read_formula,
    species_fraction,
)
from app.models.domain import Unit
from app.schemas.run_solutions import (
    RunSolutionDeclare,
    SpeciesLineDeclaration,
    StockLineDeclaration,
)
from app.schemas.run_volumes import DensityFromConstant
from app.services.solution_strengths import SolutionRefused, solution_strengths
from app.services.species import PartNumbers, SpeciesNumbers


def _unit(symbol, base=None, factor=None):
    unit = Unit(
        id=uuid4(),
        symbol=symbol,
        name=symbol,
        unit_type="test",
        base_unit_id=base.id if base is not None else None,
    )
    unit.set_conversion_factor(factor)
    unit.base_unit = base
    return unit


@pytest.fixture
def units():
    roots = {symbol: _unit(symbol) for symbol in ("g/L", "g/kg", "mM", "mL/L", "%")}
    return roots | {
        "% w/w": _unit("% w/w", roots["g/kg"], Fraction(10)),
        "% w/v": _unit("% w/v", roots["g/L"], Fraction(10)),
        "M": _unit("M", roots["mM"], Fraction(1000)),
        "% v/v": _unit("% v/v", roots["mL/L"], Fraction(10)),
    }


@pytest.fixture
def formulas():
    return {
        code: read_formula(text, FormulaKind.MOLECULAR, charge=charge)
        for code, text, charge in (
            ("glucose", "C6H12O6", 0),
            ("water", "H2O", 0),
            ("d_glucose_monohydrate", "C6H14O7", 0),
            ("glycerol", "C3H8O3", 0),
            ("ammonia", "H3N", 0),
            ("ammonium_hydroxide", "H5NO", 0),
            ("ammonium", "H4N", 1),
            ("hydroxide", "HO", -1),
        )
    }


@pytest.fixture
def catalogue(formulas):
    parts = {
        "d_glucose_monohydrate": ("glucose", "water"),
        "ammonium_hydroxide": ("ammonium", "hydroxide"),
    }
    return {
        code: SpeciesNumbers(
            molar_mass(formula),
            None,
            tuple(
                PartNumbers(part, 1, species_fraction(formula, formulas[part], 1))
                for part in parts.get(code, ())
            ),
        )
        for code, formula in formulas.items()
    } | {"biomass": SpeciesNumbers(None, None, ())}


@pytest.fixture
def build(units, catalogue):
    def build_recipe(*lines, name="Feed", stocks: Mapping[UUID, RunSolutionDeclare] | None = None):
        key = uuid4()
        solutions = {key: RunSolutionDeclare(name=name, lines=list(lines))}
        solutions.update(stocks or {})
        return solution_strengths(key, solutions, units, catalogue)

    return build_recipe


def _species(species, value, unit, **fields):
    return SpeciesLineDeclaration(kind="species", species=species, value=value, unit=unit, **fields)


def _stock(stock_id, value, unit="mL/L"):
    return StockLineDeclaration(kind="solution", solution_id=stock_id, value=value, unit=unit)


def _density(grams_per_liter):
    return DensityFromConstant(form="constant", g_per_l=grams_per_liter, source="Lab measurement")


def test_a_mass_fraction_line_is_grams_per_gram(build):
    built = build(_species("glucose", 550, "g/kg"))

    assert built.per_gram == {"glucose": 0.55}
    assert built.per_litre == {}
    assert built.density is None


def test_an_ingredient_line_credits_its_parts(build):
    built = build(_species("d_glucose_monohydrate", 550, "g/kg", used_by_cells="no"))

    assert {species: round(value * 1000, 1) for species, value in built.per_gram.items()} == {
        "glucose": 500.0,
        "water": 50.0,
    }
    assert built.used_by_cells == {"glucose": "no", "water": "no"}


@pytest.mark.parametrize(("dose", "unit"), [(20, "mL/L"), (2, "% v/v")])
def test_a_nested_stock_is_flattened_at_its_dose(build, dose, unit):
    stock_id = uuid4()
    stock = RunSolutionDeclare(name="Glucose stock", lines=[_species("glucose", 20, "% w/v")])

    built = build(_stock(stock_id, dose, unit), stocks={stock_id: stock})

    assert built.per_litre == {"glucose": 4.0}
    assert built.per_gram == {}


@pytest.mark.parametrize("through_another", [False, True], ids=["direct", "through_another"])
def test_a_solution_that_names_itself_is_refused(units, catalogue, through_another):
    a, b = uuid4(), uuid4()
    solutions = {
        a: RunSolutionDeclare(
            name="A", lines=[_species("glucose", 1, "g/L"), _stock(b if through_another else a, 20)]
        ),
        b: RunSolutionDeclare(name="B", lines=[_stock(a, 20)]),
    }

    with pytest.raises(SolutionRefused) as error:
        solution_strengths(a, solutions, units, catalogue)

    assert error.value.code == "solution_cycle"
    assert error.value.context["solution"] == "A"
    assert error.value.context["entry"] == 1
    assert error.value.context["path"] == (("A", "B", "A") if through_another else ("A", "A"))


def test_a_bare_percent_is_not_a_strength(build):
    with pytest.raises(SolutionRefused) as error:
        build(_species("glucose", 10, "%"))

    assert error.value.code == "solution_unit_not_strength"
    assert error.value.context["line"] == 0


@pytest.mark.parametrize(("value", "expected"), [(-100, -0.1), (1200, 1.2)])
def test_a_mass_fraction_outside_zero_to_one_is_refused(build, value, expected):
    with pytest.raises(SolutionRefused) as error:
        build(_species("glucose", value, "g/kg"))

    assert error.value.code == "solution_strength_out_of_range"
    assert error.value.context["value"] == expected


def test_mass_fractions_above_one_in_sum_are_refused(build):
    with pytest.raises(SolutionRefused) as error:
        build(_species("d_glucose_monohydrate", 60, "% w/w"), _species("water", 50, "% w/w"))

    assert error.value.code == "solution_fractions_exceed_one"
    assert error.value.context["value"] == 1.1


def test_a_molarity_converts_through_the_formula(build):
    built = build(_species("glucose", 0.5, "M"))

    assert built.per_litre == {"glucose": pytest.approx(90.078)}


def test_a_molarity_of_a_row_without_a_formula_is_refused(build):
    with pytest.raises(SolutionRefused) as error:
        build(_species("biomass", 0.5, "mM"))

    assert error.value.code == "solution_molarity_without_formula"


def test_a_volume_fraction_line_needs_the_density_of_what_was_diluted(build):
    with pytest.raises(SolutionRefused) as error:
        build(_species("glycerol", 10, "mL/L"))

    assert error.value.code == "solution_density_missing"
    assert error.value.context["line"] == 0
    built = build(_species("glycerol", 10, "mL/L", density=_density(1261)))
    assert built.per_litre == {"glycerol": pytest.approx(12.61)}


def test_a_nested_mass_fraction_stock_needs_its_density(build):
    stock_id = uuid4()
    line = _species("glucose", 500, "g/kg")
    stock = RunSolutionDeclare(name="Glucose stock", lines=[line])

    with pytest.raises(SolutionRefused) as error:
        build(_species("water", 1, "g/L"), _stock(stock_id, 10), stocks={stock_id: stock})

    assert error.value.code == "solution_density_missing"
    assert error.value.context["solution"] == "Glucose stock"
    assert error.value.context["entry"] == 1
    stock = RunSolutionDeclare(name="Glucose stock", lines=[line], density=_density(1230))
    built = build(_stock(stock_id, 10), stocks={stock_id: stock})
    assert built.per_litre == {"glucose": pytest.approx(6.15)}


def test_a_solution_without_lines_is_named(build):
    stock_id = uuid4()
    stock = RunSolutionDeclare(name="Trace elements", lines=[])

    built = build(_stock(stock_id, 1), stocks={stock_id: stock})

    assert built.without_recipe == ("Trace elements",)
    assert built.per_litre == built.per_gram == {}
    assert build(name="Acid").without_recipe == ("Acid",)


def test_a_line_states_whether_the_cells_use_it(build):
    line = _species("glucose", 50, "g/kg", used_by_cells="no")
    stock_id = uuid4()
    stock = RunSolutionDeclare(
        name="Stock", lines=[_species("glucose", 2, "g/L", used_by_cells="yes")]
    )

    assert build(line).used_by_cells == {"glucose": "no"}
    assert build(_stock(stock_id, 1), stocks={stock_id: stock}).used_by_cells == {"glucose": "yes"}
    with pytest.raises(SolutionRefused) as error:
        build(line, _stock(stock_id, 1), stocks={stock_id: stock})

    assert error.value.code == "solution_used_by_cells_conflict"
    assert error.value.context["entry"] == 1


def test_ammonia_and_ammonium_hydroxide_carry_different_nitrogen(build, formulas):
    ammonia = build(_species("ammonia", 28, "% w/w"))
    hydroxide = build(_species("ammonium_hydroxide", 28, "% w/w"))
    ammonia_n = element_mass_fraction(formulas["ammonia"], "N")
    ammonium_n = element_mass_fraction(formulas["ammonium"], "N")

    assert ammonia_n is not None and ammonium_n is not None
    assert ammonia.per_gram == {"ammonia": 0.28}
    assert round(ammonia.per_gram["ammonia"] * ammonia_n * 100, 2) == 23.03
    assert round(hydroxide.per_gram["ammonium"], 5) == 0.14412
    assert round(hydroxide.per_gram["ammonium"] * ammonium_n * 100, 2) == 11.19


def test_a_biomass_line_is_a_strength_like_any_other(build):
    assert build(_species("biomass", 5, "g/L")).per_litre == {"biomass": 5.0}


def test_a_solution_has_no_amount():
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        RunSolutionDeclare.model_validate({"name": "Base", "lines": [], "amount": 1})


@pytest.mark.parametrize("missing", ["value", "unit"])
def test_a_line_without_a_value_or_a_unit_is_refused(missing):
    line = {"kind": "species", "species": "glucose", "value": 500, "unit": "g/L"}
    del line[missing]

    with pytest.raises(ValidationError) as error:
        RunSolutionDeclare.model_validate({"name": "Feed", "lines": [line]})

    assert error.value.errors()[0]["loc"] == ("lines", 0, "species", missing)
    assert error.value.errors()[0]["type"] == "missing"


@pytest.mark.parametrize(
    ("line", "code"),
    [
        (_stock(uuid4(), 20), "solution_not_declared"),
        (_stock(uuid4(), 20, "% w/w"), "solution_unit_not_strength"),
        (_species("unlisted", 20, "g/L"), "solution_species_unknown"),
        (_species("glucose", 20, "unknown"), "solution_unit_not_strength"),
        (_species("glucose", -20, "g/L"), "solution_strength_out_of_range"),
    ],
)
def test_an_invalid_nested_line_names_its_solution_and_root_entry(build, line, code):
    stock_id = uuid4()
    stock = RunSolutionDeclare(name="Stock", lines=[_species("water", 1, "g/L"), line])

    with pytest.raises(SolutionRefused) as error:
        build(_species("water", 5, "g/L"), _stock(stock_id, 20), stocks={stock_id: stock})

    assert error.value.code == code
    assert error.value.context["solution"] == "Stock"
    assert error.value.context["line"] == 1
    assert error.value.context["entry"] == 1
