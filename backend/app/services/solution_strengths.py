"""Flatten declared solution recipes into species strengths on their stated bases."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from math import fsum
from uuid import UUID

from app.kernel.refusals import CodedError
from app.models.domain import Unit
from app.schemas.run_solutions import (
    RunSolutionDeclare,
    SolutionLineDeclaration,
    SpeciesLineDeclaration,
    StockLineDeclaration,
)
from app.services.reactor_record import DensityConstant
from app.services.species import SpeciesNumbers
from app.services.species_conversion import MOLAR_ROOTS, root_pair
from app.services.unit_conversion import conversion_root, normalize_value

SOLUTION_CYCLE = "solution_cycle"
SOLUTION_NOT_DECLARED = "solution_not_declared"
SOLUTION_UNIT_NOT_STRENGTH = "solution_unit_not_strength"
SOLUTION_MOLARITY_WITHOUT_FORMULA = "solution_molarity_without_formula"
SOLUTION_STRENGTH_OUT_OF_RANGE = "solution_strength_out_of_range"
SOLUTION_FRACTIONS_EXCEED_ONE = "solution_fractions_exceed_one"
SOLUTION_DENSITY_MISSING = "solution_density_missing"
SOLUTION_DELIVERIES_DISJOINT = "solution_deliveries_disjoint"
SOLUTION_SPECIES_UNKNOWN = "solution_species_unknown"
SOLUTION_USED_BY_CELLS_CONFLICT = "solution_used_by_cells_conflict"
SOLUTION_UNIT_NOT_AMOUNT = "solution_unit_not_amount"

_STRENGTH_ROOTS = {"g/L", "g/kg", "mL/L", *MOLAR_ROOTS}


class SolutionRefused(CodedError, ValueError):
    """A recipe that cannot be built, with the location and reason for the refusal."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        solution: str,
        line: int | None = None,
        entry: int | None = None,
        value: float | None = None,
        path: tuple[str, ...] = (),
    ) -> None:
        self.solution = solution
        super().__init__(
            message,
            code=code,
            context={
                "solution": solution,
                "line": line,
                "entry": entry,
                "value": value,
                "path": path,
            },
        )


@dataclass(frozen=True, slots=True)
class Strengths:
    """Species grams per gram or liter of solution, with declared density and recipe evidence."""

    per_gram: Mapping[str, float]
    per_liter: Mapping[str, float]
    density: DensityConstant | None
    without_recipe: tuple[str, ...]
    used_by_cells: Mapping[str, str]


def _normalized_line(
    line: SolutionLineDeclaration, units: Mapping[str, Unit], refusal: partial[SolutionRefused]
) -> tuple[str, float]:
    unit = units.get(line.unit)
    root = conversion_root(unit) if unit is not None else None
    allowed = {"mL/L"} if isinstance(line, StockLineDeclaration) else _STRENGTH_ROOTS
    if root is None or root.symbol not in allowed:
        raise refusal(
            SOLUTION_UNIT_NOT_STRENGTH,
            f"{line.unit!r} is not a strength unit for a {line.kind} line",
        )
    value = normalize_value(line.value, unit, root)
    assert value is not None
    if root.symbol == "g/kg":
        value /= 1000
    if line.value < 0 or value < 0 or (root.symbol == "g/kg" and value > 1):
        invalid = value if root.symbol == "g/kg" else line.value
        raise refusal(
            SOLUTION_STRENGTH_OUT_OF_RANGE,
            f"Strength {invalid:g} is outside its range",
            value=invalid,
        )
    return root.symbol, value


def _species_strength(
    line: SpeciesLineDeclaration,
    root: str,
    value: float,
    numbers: SpeciesNumbers,
    refusal: partial[SolutionRefused],
) -> float:
    pair = root_pair(root, "g/L")
    if pair is not None:
        if numbers.molar_mass is None:
            raise refusal(
                SOLUTION_MOLARITY_WITHOUT_FORMULA,
                f"{line.species!r} has no formula for its molarity",
            )
        return value * float(pair.grams_per_molar_unit(numbers.molar_mass))
    if root == "mL/L":
        if line.density is None:
            raise refusal(
                SOLUTION_DENSITY_MISSING,
                f"The volume fraction of {line.species!r} needs its density",
            )
        return (value / 1000) * line.density.g_per_l
    return value


def _merge_usage(
    usage: dict[str, str], species: str, answer: str, refusal: partial[SolutionRefused]
) -> None:
    if usage.setdefault(species, answer) != answer:
        raise refusal(
            SOLUTION_USED_BY_CELLS_CONFLICT, f"Conflicting used-by-cells answers for {species!r}"
        )


def solution_strengths(
    solution_id: UUID,
    solutions: Mapping[UUID, RunSolutionDeclare],
    units: Mapping[str, Unit],
    catalogue: Mapping[str, SpeciesNumbers],
) -> Strengths:
    """Build a recipe's strengths, expanding each stock at its declared dose.

    Raises:
        SolutionRefused: A line or a referenced solution prevents building the recipe.
    """
    if solution_id not in solutions:
        raise SolutionRefused(
            SOLUTION_NOT_DECLARED,
            f"Solution {solution_id} is not declared",
            solution=str(solution_id),
        )

    def build(current: UUID, path: tuple[UUID, ...], entry: int | None) -> Strengths:
        solution = solutions[current]
        path = (*path, current)
        per_gram: defaultdict[str, float] = defaultdict(float)
        per_liter: defaultdict[str, float] = defaultdict(float)
        without_recipe = [] if solution.lines else [solution.name]
        used_by_cells: dict[str, str] = {}
        fractions: list[float] = []
        for index, line in enumerate(solution.lines):
            root_entry = index if entry is None else entry
            refusal = partial(SolutionRefused, solution=solution.name, line=index, entry=root_entry)
            root, value = _normalized_line(line, units, refusal)
            if isinstance(line, StockLineDeclaration):
                stock_id = line.solution_id
                if stock_id not in solutions:
                    raise refusal(SOLUTION_NOT_DECLARED, f"Stock {stock_id} is not declared")
                if stock_id in path:
                    names = tuple(solutions[key].name for key in (*path, stock_id))
                    raise refusal(
                        SOLUTION_CYCLE,
                        f"Solution cycle: {' → '.join(names)}",
                        solution=names[0],
                        path=names,
                    )
                stock = build(stock_id, path, root_entry)
                dose = value / 1000
                for species, strength in stock.per_liter.items():
                    per_liter[species] += strength * dose
                if stock.per_gram:
                    if stock.density is None:
                        stock_name = solutions[stock_id].name
                        raise refusal(
                            SOLUTION_DENSITY_MISSING,
                            f"Stock {stock_name!r} needs a density for its mass fractions",
                            solution=stock_name,
                            line=None,
                        )
                    grams_per_liter = stock.density.g_per_l * dose
                    for species, strength in stock.per_gram.items():
                        per_liter[species] += strength * grams_per_liter
                without_recipe.extend(stock.without_recipe)
                for species, answer in stock.used_by_cells.items():
                    _merge_usage(used_by_cells, species, answer, refusal)
                continue

            numbers = catalogue.get(line.species)
            if numbers is None:
                raise refusal(SOLUTION_SPECIES_UNKNOWN, f"Species {line.species!r} is unknown")
            strength = _species_strength(line, root, value, numbers, refusal)
            target = per_liter
            if root == "g/kg":
                fractions.append(strength)
                target = per_gram
            credits = (
                [(part.species, strength * part.grams_per_gram) for part in numbers.gives]
                if numbers.gives
                else [(line.species, strength)]
            )
            for species, grams in credits:
                target[species] += grams
                if line.used_by_cells is not None:
                    _merge_usage(used_by_cells, species, line.used_by_cells, refusal)

        total = fsum(fractions)
        if total > 1:
            raise SolutionRefused(
                SOLUTION_FRACTIONS_EXCEED_ONE,
                f"Mass fractions of {solution.name!r} sum to {total:g} g/g",
                solution=solution.name,
                entry=entry,
                value=total,
            )
        density = solution.density
        return Strengths(
            dict(per_gram),
            dict(per_liter),
            None if density is None else DensityConstant(density.g_per_l, density.source),
            tuple(without_recipe),
            used_by_cells,
        )

    return build(solution_id, (), None)
