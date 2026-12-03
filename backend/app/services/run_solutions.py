"""Read a run's declarations and flatten their recipes against the current catalog."""

from collections.abc import Iterator, Mapping
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import RunSolution, Species
from app.schemas.run_solutions import (
    BottleScale,
    RunSolutionDeclare,
    RunSolutionRead,
    RunSolutionsResponse,
    SolutionHolds,
    SolutionLineDeclaration,
    SolutionNotBuilt,
    SpeciesLineDeclaration,
    StockLineDeclaration,
)
from app.schemas.run_volumes import DensityFromConstant, MetricReference
from app.services.run_commands import visible_run
from app.services.solution_strengths import SolutionRefused, solution_strengths
from app.services.species import SpeciesNumbers, numbers
from app.services.unit_resolution import load_unit_resolver


class _SpeciesCatalog(Mapping[str, SpeciesNumbers]):
    """Resolve each referenced species on demand so a bad formula affects only its recipes."""

    def __init__(self, db: Session, species_codes: set[str]) -> None:
        self._db = db
        self._rows = {
            row.code: row
            for row in db.scalars(select(Species).where(Species.code.in_(species_codes)))
        }
        self._computed: dict[str, SpeciesNumbers] = {}

    def __getitem__(self, code: str) -> SpeciesNumbers:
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
        return iter(self._rows)

    def __len__(self) -> int:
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


def read_solutions(db: Session, workspace_id: UUID, run_id: UUID) -> RunSolutionsResponse:
    """Return a visible run's solutions in name order, with strengths or a refusal for each."""
    run = visible_run(db, workspace_id, run_id)
    rows = (
        db.scalars(
            select(RunSolution)
            .where(RunSolution.run_id == run.id, RunSolution.workspace_id == workspace_id)
            .options(joinedload(RunSolution.channel), joinedload(RunSolution.lines))
        )
        .unique()
        .all()
    )
    if not rows:
        return RunSolutionsResponse(run_id=run.id, solutions=[])

    resolver = load_unit_resolver(db)
    units = {
        unit.symbol: unit
        for row in rows
        for line in row.lines
        if (unit := resolver.by_id(line.unit_id)) is not None
    }
    declarations = {row.id: solution_declaration(row) for row in rows}
    catalog = _SpeciesCatalog(
        db,
        {line.species_code for row in rows for line in row.lines if line.species_code is not None},
    )
    solutions = []
    for row in sorted(rows, key=lambda row: row.name):
        holds = not_built = None
        try:
            strengths = solution_strengths(row.id, declarations, units, catalog)
            holds = SolutionHolds(
                per_gram=dict(strengths.per_gram),
                per_liter=dict(strengths.per_liter),
                without_recipe=list(strengths.without_recipe),
            )
        except SolutionRefused as error:
            not_built = SolutionNotBuilt(code=error.code, message=str(error))
        except Refusal as error:
            detail = error.detail
            assert isinstance(detail, dict)
            not_built = SolutionNotBuilt(
                code=str(detail["code"]), message=str(error.__cause__ or error)
            )
        solutions.append(
            RunSolutionRead(
                id=row.id,
                declaration=declarations[row.id],
                channel=(
                    None
                    if row.channel is None
                    else MetricReference.model_validate(row.channel, from_attributes=True)
                ),
                holds=holds,
                not_built=not_built,
                actor_name=row.actor_name,
                declared_at=row.declared_at,
            )
        )
    return RunSolutionsResponse(run_id=run.id, solutions=solutions)
