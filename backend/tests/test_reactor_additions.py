"""Species deliveries and balance inputs from stated additions."""

from dataclasses import replace
from fractions import Fraction
from uuid import uuid4

import pytest

from app.core.composition import ElementFractions, FormulaKind, read_formula
from app.models.domain import Unit
from app.schemas.run_solutions import (
    AdditionDeclare,
    RunSolutionDeclare,
    SpeciesLineDeclaration,
    StockLineDeclaration,
)
from app.services.balance.kernel.balance import species_balance
from app.services.balance.kernel.balance_results import SpeciesBalance
from app.services.balance.kernel.elements import (
    ClosureEntry,
    Element,
    ElementClosure,
    UsedByCells,
    element_closure,
)
from app.services.balance.kernel.record import (
    ControllerVolume,
    DensityConstant,
    ReactorRecord,
    Series,
    SpeciesSort,
)
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.run_facts.terms import (
    added_species,
)
from app.services.solution_strengths import SolutionRefused, Strengths, solution_strengths
from app.services.species import SpeciesNumbers


@pytest.fixture
def addition_units():
    units = {symbol: Unit(symbol=symbol) for symbol in ("kg", "L", "g/L", "mL/L")}
    for symbol, root in (("g", "kg"), ("mL", "L")):
        unit = Unit(symbol=symbol, base_unit=units[root])
        unit.set_conversion_factor(Fraction(1, 1000))
        units[symbol] = unit
    return units


def _carbon_closure(additions):
    record = ReactorRecord(
        volume=ControllerVolume(Series([0, 10], [1.0, 1.0])),
        concentrations_g_per_l={"glucose": Series([0, 10], [20.0, 0.0])},
        charges_g=additions,
        sorts={"yeast_extract": SpeciesSort.UNASSAYED},
    )
    result = element_closure(
        record,
        {
            "glucose": ClosureEntry(read_formula("C6H12O6", FormulaKind.MOLECULAR)),
            "yeast_extract": ClosureEntry(ElementFractions({"C": 0.40}), UsedByCells.YES),
        },
        Element.CARBON,
        0,
        10,
        absent={"carbon_dioxide"},
        max_bracket_gap_hours=10,
    )
    assert isinstance(result, ElementClosure), result
    return result


def test_a_batch_medium_puts_its_unassayed_carbon_into_in(addition_units):
    additions = {"Medium": [AdditionDeclare(time_hours=0, amount=1, unit="L")]}
    strengths = {"Medium": Strengths({}, {"yeast_extract": 10}, None, (), {})}

    added = added_species(additions, strengths, addition_units)

    assert added.charges_g == {"yeast_extract": ((0.0, 10.0),)}
    closure = _carbon_closure(added.charges_g)
    assert closure.terms["yeast_extract"].start_mol == pytest.approx(0.333028)
    assert closure.totals.in_mol == pytest.approx(0.999117)
    assert closure.unassayed_share == pytest.approx(0.333322, abs=5e-7)


def test_a_bolus_between_two_observations_delivers_its_glucose(addition_units):
    additions = {"Feed": [AdditionDeclare(time_hours=14, amount=50, unit="mL")]}
    strengths = {"Feed": Strengths({}, {"glucose": 500}, None, (), {})}

    added = added_species(additions, strengths, addition_units)

    assert added.delivered_g == {"glucose": ((14.0, pytest.approx(25.0)),)}
    record = ReactorRecord(
        volume=ControllerVolume(Series([10, 20], [1.0, 1.0])),
        concentrations_g_per_l={"glucose": Series([10, 20], [20.0, 5.0])},
        delivered_g=added.delivered_g,
    )
    result = species_balance(record, "glucose", 10, 20, max_bracket_gap_hours=10)
    assert isinstance(result, SpeciesBalance), result
    assert result.delivered_g == pytest.approx(25.0)
    assert result.net_formation_g == pytest.approx(-40.0)


@pytest.mark.parametrize(("hour", "delivered", "formation"), [(0.5, 0, -15), (1.0, 25, -40)])
def test_an_addition_at_the_first_observation_counts_as_delivered(
    addition_units, hour, delivered, formation
):
    additions = {"Feed": [AdditionDeclare(time_hours=hour, amount=50, unit="mL")]}
    strengths = {"Feed": Strengths({}, {"glucose": 500}, None, (), {})}
    with_addition = ReactorRecord(
        volume=ControllerVolume(Series([1, 10], [1.0, 1.0])),
        concentrations_g_per_l={"glucose": Series([1, 10], [20.0, 5.0])},
        delivered_g=added_species(additions, strengths, addition_units).delivered_g,
    )

    result = species_balance(with_addition, "glucose", 1, 10, max_bracket_gap_hours=10)
    assert isinstance(result, SpeciesBalance), result
    assert (result.start_amount_g, result.delivered_g, result.net_formation_g) == (
        20,
        delivered,
        formation,
    )


def test_an_inoculum_puts_the_carbon_of_its_medium_into_in(addition_units):
    medium_id, inoculum_id = uuid4(), uuid4()
    recipes = {
        medium_id: RunSolutionDeclare(
            name="Seed medium",
            lines=[
                SpeciesLineDeclaration(
                    kind="species", species="yeast_extract", value=10, unit="g/L"
                )
            ],
        ),
        inoculum_id: RunSolutionDeclare(
            name="Inoculum",
            lines=[
                SpeciesLineDeclaration(kind="species", species="biomass", value=2, unit="g/L"),
                StockLineDeclaration(
                    kind="solution", solution_id=medium_id, value=1000, unit="mL/L"
                ),
            ],
        ),
    }
    catalog = {name: SpeciesNumbers(None, None, ()) for name in ("biomass", "yeast_extract")}
    inoculum = solution_strengths(inoculum_id, recipes, addition_units, catalog)
    assert inoculum.per_liter == {"biomass": 2.0, "yeast_extract": 10.0}

    added = added_species(
        {"Inoculum": [AdditionDeclare(time_hours=0, amount=75, unit="mL")]},
        {"Inoculum": inoculum},
        addition_units,
    )

    assert added.charges_g == {
        "yeast_extract": ((0.0, pytest.approx(0.75)),),
        "biomass": ((0.0, pytest.approx(0.15)),),
    }
    closure = _carbon_closure(added.charges_g)
    assert closure.terms["yeast_extract"].start_mol == pytest.approx(0.024977, abs=5e-7)
    assert closure.totals.in_mol == pytest.approx(0.691066)
    assert closure.unassayed_share == pytest.approx(0.036143, abs=5e-7)


def test_a_mass_addition_of_a_per_volume_solution_needs_its_density(addition_units):
    additions = {"Feed": [AdditionDeclare(time_hours=2, amount=100, unit="g")]}
    recipe = Strengths({}, {"glucose": 500}, None, (), {})
    with_density = replace(recipe, density=DensityConstant(1186.45, "Supplier sheet"))

    added = added_species(additions, {"Feed": with_density}, addition_units)
    with pytest.raises(SolutionRefused) as error:
        added_species(additions, {"Feed": recipe}, addition_units)

    assert round(added.delivered_g["glucose"][0][1], 2) == 42.14
    assert error.value.code == "solution_density_missing"
    assert error.value.context["solution"] == "Feed"
    assert recipe.per_gram == {}
    assert recipe.per_liter == {"glucose": 500}


def test_an_addition_in_a_strength_unit_is_refused(addition_units):
    additions = {"Feed": [AdditionDeclare(time_hours=14, amount=50, unit="g/L")]}
    strengths = {"Feed": Strengths({}, {"glucose": 500}, None, (), {})}

    with pytest.raises(SolutionRefused) as error:
        added_species(additions, strengths, addition_units)

    assert error.value.code == "solution_unit_not_amount"
    assert error.value.context["solution"] == "Feed"


def test_additions_for_one_species_come_out_in_time_order(addition_units):
    additions = {
        "Feed": [
            AdditionDeclare(time_hours=14, amount=50, unit="mL"),
            AdditionDeclare(time_hours=2, amount=20, unit="mL"),
        ],
        "Other feed": [AdditionDeclare(time_hours=8, amount=10, unit="mL")],
    }
    strengths = {
        "Feed": Strengths({}, {"glucose": 500}, None, (), {}),
        "Other feed": Strengths({}, {"glucose": 100}, None, (), {}),
    }

    added = added_species(additions, strengths, addition_units)

    assert added.delivered_g == {
        "glucose": ((2.0, pytest.approx(10.0)), (8.0, 1.0), (14.0, pytest.approx(25.0)))
    }
    assert [entry.time_hours for entry in additions["Feed"]] == [14.0, 2.0]


def test_the_balance_refuses_a_negative_delivered_step(addition_units):
    additions = {"Feed": [AdditionDeclare(time_hours=14, amount=-50, unit="mL")]}
    strengths = {"Feed": Strengths({}, {"glucose": 500}, None, (), {})}
    record = ReactorRecord(
        volume=ControllerVolume(Series([10, 20], [1.0, 1.0])),
        concentrations_g_per_l={"glucose": Series([10, 20], [20.0, 5.0])},
        delivered_g=added_species(additions, strengths, addition_units).delivered_g,
    )

    assert species_balance(record, "glucose", 10, 20, max_bracket_gap_hours=10) == Refusal(
        RefusalReason.DECREASING_COUNTER, Channel.DELIVERED, "glucose", 14.0
    )
