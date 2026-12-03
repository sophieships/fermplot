"""Read and change run recipes validated against the current catalog."""

from collections.abc import Iterator, Mapping
from itertools import pairwise
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.authorization import workspace_not_found
from app.core.clock import transaction_now
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    Run,
    RunSolution,
    RunSolutionLine,
    Species,
    TargetType,
    Unit,
)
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
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_commands import locked_run, visible_run
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_volume_sources import require_metric_kind
from app.services.solution_strengths import (
    SOLUTION_CYCLE,
    SOLUTION_DENSITY_MISSING,
    SOLUTION_MOLARITY_WITHOUT_FORMULA,
    SOLUTION_NOT_DECLARED,
    SOLUTION_SPECIES_UNKNOWN,
    SOLUTION_STRENGTH_OUT_OF_RANGE,
    SOLUTION_UNIT_NOT_STRENGTH,
    SOLUTION_USED_BY_CELLS_CONFLICT,
    SolutionRefused,
    Strengths,
    solution_strengths,
)
from app.services.species import SpeciesNumbers, numbers
from app.services.unit_resolution import load_unit_resolver

SOLUTION_INVALID = "solution_invalid"
SOLUTION_IN_USE = "solution_in_use"
_CHANNEL_KINDS = ("cumulative_mass_delivered", "cumulative_volume_delivered", "bottle_mass")
_LINE_FIELDS = {
    SOLUTION_CYCLE: "solution_id",
    SOLUTION_NOT_DECLARED: "solution_id",
    SOLUTION_DENSITY_MISSING: "density",
    SOLUTION_MOLARITY_WITHOUT_FORMULA: "unit",
    SOLUTION_SPECIES_UNKNOWN: "species",
    SOLUTION_STRENGTH_OUT_OF_RANGE: "value",
    SOLUTION_UNIT_NOT_STRENGTH: "unit",
    SOLUTION_USED_BY_CELLS_CONFLICT: "used_by_cells",
}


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


def _refuse(field: str, message: str) -> Refusal:
    return Refusal(RefusalKind.INVALID, SOLUTION_INVALID, message=message, field=field)


def _locked_solutions(db: Session, run: Run) -> dict[UUID, RunSolution]:
    rows = db.scalars(
        select(RunSolution)
        .where(RunSolution.run_id == run.id, RunSolution.workspace_id == run.workspace_id)
        .options(selectinload(RunSolution.lines).joinedload(RunSolutionLine.unit))
        .with_for_update()
    )
    return {row.id: row for row in rows}


def _validate_density(density: DensityFromConstant | None, field: str) -> None:
    if density is None:
        return
    if density.g_per_l <= 0:
        raise _refuse(f"{field}.g_per_l", "A declared density must be positive.")
    if not density.source.strip():
        raise _refuse(f"{field}.source", "A declared density states its source.")


def _validate_declaration(
    db: Session, run: Run, solution_id: UUID, declaration: RunSolutionDeclare
) -> str | None:
    if (
        db.scalar(
            select(RunSolution.id).where(
                RunSolution.run_id == run.id,
                RunSolution.id != solution_id,
                func.lower(RunSolution.name) == func.lower(declaration.name),
            )
        )
        is not None
    ):
        raise _refuse("name", f"This run already has a solution named {declaration.name!r}.")

    kind = None
    if declaration.channel_metric_id is not None:
        metric = require_metric_kind(
            db, declaration.channel_metric_id, _CHANNEL_KINDS, "channel_metric_id", _refuse
        )
        kind = metric.quantity_kind
    bottle = declaration.bottle
    if kind == "bottle_mass" and bottle is None:
        raise _refuse("bottle", "A bottle-mass channel needs a stated scale resolution.")
    if bottle is not None:
        if kind != "bottle_mass":
            raise _refuse("bottle", "Only a bottle-mass channel has bottle scale settings.")
        if bottle.resolution_g <= 0:
            raise _refuse("bottle.resolution_g", "The bottle scale resolution must be positive.")
        if any(a >= b for a, b in pairwise(bottle.change_hours)):
            raise _refuse("bottle.change_hours", "Bottle change hours must strictly increase.")
    _validate_density(declaration.density, "density")
    for index, line in enumerate(declaration.lines):
        if isinstance(line, SpeciesLineDeclaration):
            _validate_density(line.density, f"lines[{index}].density")
    return kind


def _strength_refusal(error: SolutionRefused, declaration: RunSolutionDeclare) -> Refusal:
    solution, line, entry = (error.context[key] for key in ("solution", "line", "entry"))
    if error.code == SOLUTION_CYCLE:
        # The cycle's closing edge can be in a stock, so use the entry in the submitted recipe.
        line = entry
    if solution == declaration.name and line is not None:
        field = f"lines[{line}].{_LINE_FIELDS[error.code]}"
    elif entry is not None:
        field = f"lines[{entry}].solution_id"
    else:
        field = "density" if error.code == SOLUTION_DENSITY_MISSING else "lines"
    return _refuse(field, f"Solution {solution!r}. {error}")


def _validate_strengths(
    db: Session,
    rows: dict[UUID, RunSolution],
    solution_id: UUID,
    declaration: RunSolutionDeclare,
    channel_kind: str | None,
) -> dict[str, Unit]:
    recipes = {solution_id: declaration}
    recipes.update(
        {key: solution_declaration(row) for key, row in rows.items() if key != solution_id}
    )
    resolver = load_unit_resolver(db)
    symbols = {line.unit for recipe in recipes.values() for line in recipe.lines}
    units = {
        symbol: unit for symbol in symbols if (unit := resolver.resolve(symbol).unit) is not None
    }
    catalog = _SpeciesCatalog(
        db,
        {
            line.species
            for recipe in recipes.values()
            for line in recipe.lines
            if isinstance(line, SpeciesLineDeclaration)
        },
    )
    strengths: dict[UUID, Strengths] = {}
    for key, recipe in recipes.items():
        kind = channel_kind
        if key != solution_id:
            channel = rows[key].channel
            kind = channel.quantity_kind if channel is not None else None
        try:
            built = solution_strengths(key, recipes, units, catalog)
            if built.density is None and (
                (kind in ("cumulative_mass_delivered", "bottle_mass") and built.per_liter)
                or (kind == "cumulative_volume_delivered" and built.per_gram)
            ):
                raise SolutionRefused(
                    SOLUTION_DENSITY_MISSING,
                    f"A {kind} channel needs the solution's density for its composition.",
                    solution=recipe.name,
                )
        except SolutionRefused as error:
            raise _strength_refusal(error, declaration) from error
        except Refusal as error:
            raise _refuse("lines", f"Solution {recipe.name!r}. {error}") from error
        strengths[key] = built
    try:
        _validate_usage(recipes, solution_id, strengths, catalog)
    except SolutionRefused as error:
        raise _strength_refusal(error, declaration) from error
    return units


def _validate_usage(
    recipes: Mapping[UUID, RunSolutionDeclare],
    solution_id: UUID,
    strengths: Mapping[UUID, Strengths],
    catalog: Mapping[str, SpeciesNumbers],
) -> None:
    usage: dict[str, tuple[str, str]] = {}
    for key, built in strengths.items():
        name = recipes[key].name
        for species, answer in built.used_by_cells.items():
            previous, other = usage.setdefault(species, (answer, name))
            if previous != answer:
                declaration = recipes[solution_id]
                line, entry = _usage_location(declaration, species, strengths, catalog)
                raise SolutionRefused(
                    SOLUTION_USED_BY_CELLS_CONFLICT,
                    f"{other!r} and {name!r} disagree on used-by-cells for {species!r}.",
                    solution=declaration.name,
                    line=line,
                    entry=entry,
                )


def _usage_location(
    declaration: RunSolutionDeclare,
    species: str,
    strengths: Mapping[UUID, Strengths],
    catalog: Mapping[str, SpeciesNumbers],
) -> tuple[int | None, int | None]:
    for index, line in enumerate(declaration.lines):
        if isinstance(line, StockLineDeclaration):
            if species in strengths[line.solution_id].used_by_cells:
                return None, index
        elif line.used_by_cells is not None:
            parts = catalog[line.species].gives
            if species in ([part.species for part in parts] if parts else [line.species]):
                return index, None
    return None, None


def _store_recipe(
    db: Session,
    context: CommandContext,
    row: RunSolution,
    declaration: RunSolutionDeclare,
    units: Mapping[str, Unit],
) -> None:
    row.name = declaration.name
    row.channel_metric_id = declaration.channel_metric_id
    row.density_g_per_l = declaration.density.g_per_l if declaration.density else None
    row.density_source = declaration.density.source if declaration.density else None
    row.lot = declaration.lot
    row.resolution_g = declaration.bottle.resolution_g if declaration.bottle else None
    row.bottle_change_hours = (
        (declaration.bottle.change_hours or None) if declaration.bottle else None
    )
    row.principal_id = context.actor.id
    row.actor_name = context.audit.actor_name
    row.declared_at = transaction_now(db)
    db.flush()
    for position, line in enumerate(declaration.lines):
        species = line if isinstance(line, SpeciesLineDeclaration) else None
        density = species.density if species else None
        db.add(
            RunSolutionLine(
                id=uuid4(),
                solution_id=row.id,
                run_id=row.run_id,
                position=position,
                unit_id=units[line.unit].id,
                value=line.value,
                species_code=species.species if species else None,
                nested_solution_id=line.solution_id
                if isinstance(line, StockLineDeclaration)
                else None,
                used_by_cells=species.used_by_cells if species else None,
                density_g_per_l=density.g_per_l if density else None,
                density_source=density.source if density else None,
            )
        )
    db.flush()
    db.expire(row, ["lines"])


def _evidence(row: RunSolution) -> dict[str, JsonValue]:
    return {
        **solution_declaration(row).model_dump(mode="json"),
        "id": str(row.id),
        "actor_name": row.actor_name,
        "declared_at": row.declared_at.isoformat(),
    }


def _result(
    db: Session,
    context: CommandContext,
    run: Run,
    solution_id: UUID,
    before: dict[str, JsonValue] | None,
    after: dict[str, JsonValue] | None,
) -> CommandResult:
    data_revision = run.data_revision
    if before is not None or after is not None:
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.CREATE
            if before is None
            else AuditAction.DELETE
            if after is None
            else AuditAction.UPDATE,
            target_type=TargetType.RUN_SOLUTION,
            target_id=str(solution_id),
            before=before,
            after=after,
            workspace_id=run.workspace_id,
        )
        (revision,) = bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
        data_revision = revision.data_revision
    return CommandResult(
        status_code=201 if before is None and after is not None else 200,
        result_kind="run_solution",
        result_id=solution_id,
        record_revision=data_revision,
        context_revision=None,
    )


def declare_solution(
    db: Session, context: CommandContext, run_id: UUID, declaration: RunSolutionDeclare
) -> CommandResult:
    """Declare a recipe and move the run's data revision once."""
    run = locked_run(db, context, run_id)
    rows = _locked_solutions(db, run)
    solution_id = uuid4()
    kind = _validate_declaration(db, run, solution_id, declaration)
    units = _validate_strengths(db, rows, solution_id, declaration, kind)
    row = RunSolution(id=solution_id, run_id=run.id, workspace_id=run.workspace_id)
    db.add(row)
    _store_recipe(db, context, row, declaration, units)
    return _result(db, context, run, row.id, None, _evidence(row))


def replace_solution(
    db: Session,
    context: CommandContext,
    run_id: UUID,
    solution_id: UUID,
    declaration: RunSolutionDeclare,
) -> CommandResult:
    """Replace changed evidence under the same solution ID."""
    run = locked_run(db, context, run_id)
    rows = _locked_solutions(db, run)
    row = rows.get(solution_id)
    if row is None:
        raise workspace_not_found()
    kind = _validate_declaration(db, run, solution_id, declaration)
    units = _validate_strengths(db, rows, solution_id, declaration, kind)
    canonical = declaration.model_copy(
        update={
            "lines": [
                line.model_copy(update={"unit": units[line.unit].symbol})
                for line in declaration.lines
            ]
        }
    )
    if solution_declaration(row) == canonical:
        return _result(db, context, run, row.id, None, None)
    before = _evidence(row)
    db.execute(delete(RunSolutionLine).where(RunSolutionLine.solution_id == row.id))
    _store_recipe(db, context, row, declaration, units)
    return _result(db, context, run, row.id, before, _evidence(row))


def remove_solution(
    db: Session, context: CommandContext, run_id: UUID, solution_id: UUID
) -> CommandResult:
    """Remove a recipe that no other solution references."""
    run = locked_run(db, context, run_id)
    rows = _locked_solutions(db, run)
    row = rows.get(solution_id)
    if row is None:
        raise workspace_not_found()
    named_by = sorted(
        other.name
        for other in rows.values()
        if other.id != solution_id
        and any(line.nested_solution_id == solution_id for line in other.lines)
    )
    if named_by:
        raise Refusal(
            RefusalKind.CONFLICT,
            SOLUTION_IN_USE,
            message=f"Other solutions name {row.name!r}.",
            named_by=named_by,
        )
    before = _evidence(row)
    db.delete(row)
    db.flush()
    return _result(db, context, run, row.id, before, None)
