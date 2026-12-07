"""Read stored solution recipes in declaration form and resolve their species."""

from collections.abc import Iterator, Mapping
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import Run, RunSolution, RunSolutionAddition, RunSolutionLine, Species, Unit
from app.schemas.run_solutions import (
    BottleScale,
    RunSolutionDeclare,
    SolutionLineDeclaration,
    SolutionNotBuilt,
    SpeciesLineDeclaration,
    StockLineDeclaration,
)
from app.schemas.run_volumes import DensityFromConstant
from app.services.solution_strengths import SolutionRefused
from app.services.species import SpeciesNumbers, numbers
from app.services.unit_conversion import units_share_dimension
from app.services.unit_resolution import UnitResolver


def solution_not_built(error: SolutionRefused | Refusal) -> SolutionNotBuilt:
    """Return the stable reason and explanation of a recipe build failure."""
    if isinstance(error, SolutionRefused):
        return SolutionNotBuilt(code=error.code, message=str(error))
    detail = error.detail
    assert isinstance(detail, dict)
    return SolutionNotBuilt(code=str(detail["code"]), message=str(error.__cause__ or error))


def locked_solutions(db: Session, run: Run) -> dict[UUID, RunSolution]:
    """Lock the run's solutions and load their lines and additions."""
    rows = db.scalars(
        select(RunSolution)
        .where(RunSolution.run_id == run.id, RunSolution.workspace_id == run.workspace_id)
        .options(
            selectinload(RunSolution.lines).joinedload(RunSolutionLine.unit),
            selectinload(RunSolution.additions).joinedload(RunSolutionAddition.unit),
        )
        .with_for_update()
    )
    return {row.id: row for row in rows}


class SpeciesCatalog(Mapping[str, SpeciesNumbers]):
    """Resolve each referenced species on demand so a bad formula affects only its recipes."""

    def __init__(self, db: Session, species_codes: set[str]) -> None:
        self._db = db
        self._rows = {
            row.code: row
            for row in db.scalars(select(Species).where(Species.code.in_(species_codes)))
        }
        self._computed: dict[str, SpeciesNumbers] = {}

    def __getitem__(self, code: str) -> SpeciesNumbers:
        """Return the scientific values for a referenced species."""
        if code not in self._computed:
            row = self._rows[code]
            try:
                self._computed.update(numbers(self._db, [row]))
            except ValueError as error:
                raise Refusal(
                    RefusalKind.INVALID, "solution_species_numbers_invalid", message=str(error)
                ) from error
        return self._computed[code]

    def __iter__(self) -> Iterator[str]:
        """Iterate over the catalog's referenced species codes."""
        return iter(self._rows)

    def __len__(self) -> int:
        """Count the referenced species found in the catalog."""
        return len(self._rows)


def recipe_catalogs(
    db: Session, recipes: Mapping[UUID, RunSolutionDeclare], resolver: UnitResolver
) -> tuple[dict[str, Unit], SpeciesCatalog]:
    """Resolve catalog units and species for the lines in the given recipes."""
    symbols = {line.unit for recipe in recipes.values() for line in recipe.lines}
    units = {
        symbol: unit for symbol in symbols if (unit := resolver.resolve(symbol).unit) is not None
    }
    catalog = SpeciesCatalog(
        db,
        {
            line.species
            for recipe in recipes.values()
            for line in recipe.lines
            if isinstance(line, SpeciesLineDeclaration)
        },
    )
    return units, catalog


def rate_units(
    resolver: UnitResolver, unit_id: UUID | None, target_symbol: str
) -> tuple[Unit, Unit] | None:
    """Return a rate's configured and calculation units when compatible."""
    unit = resolver.binding_by_id(unit_id)
    target = resolver.resolve(target_symbol).unit
    if unit is not None and target is not None and units_share_dimension(unit, target):
        return unit, target
    return None


def _density(value: float | None, source: str | None) -> DensityFromConstant | None:
    if value is None:
        return None
    assert source is not None
    return DensityFromConstant(form="constant", g_per_l=value, source=source)


def solution_declaration(row: RunSolution) -> RunSolutionDeclare:
    """Return the stored recipe in the form accepted for declaration."""
    lines: list[SolutionLineDeclaration] = []
    for line in row.lines:
        if line.species_code is not None:
            lines.append(
                SpeciesLineDeclaration(
                    kind="species",
                    species=line.species_code,
                    value=line.value,
                    unit=line.unit.symbol,
                    used_by_cells=line.used_by_cells,
                    density=_density(line.density_g_per_l, line.density_source),
                )
            )
        else:
            assert line.nested_solution_id is not None
            lines.append(
                StockLineDeclaration(
                    kind="solution",
                    solution_id=line.nested_solution_id,
                    value=line.value,
                    unit=line.unit.symbol,
                )
            )
    return RunSolutionDeclare(
        name=row.name,
        channel_metric_id=row.channel_metric_id,
        rate_basis=row.rate_basis,
        lines=lines,
        density=_density(row.density_g_per_l, row.density_source),
        lot=row.lot,
        bottle=(
            None
            if row.resolution_g is None
            else BottleScale(
                resolution_g=row.resolution_g, change_hours=row.bottle_change_hours or []
            )
        ),
    )
