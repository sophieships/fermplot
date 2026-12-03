"""Read stored solution recipes in declaration form and resolve their species."""

from collections.abc import Iterator, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import RunSolution, Species
from app.schemas.run_solutions import (
    BottleScale,
    RunSolutionDeclare,
    SolutionLineDeclaration,
    SpeciesLineDeclaration,
    StockLineDeclaration,
)
from app.schemas.run_volumes import DensityFromConstant
from app.services.species import SpeciesNumbers, numbers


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
