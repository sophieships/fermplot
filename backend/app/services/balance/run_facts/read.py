"""Read a run's stored declarations, events, and volume sample order."""

from collections.abc import Collection, Mapping
from uuid import UUID

from sqlalchemy import cast, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as SqlUUID
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.feed_rates import FEED_RATES
from app.core.sample_order import (
    SampleOrder,
)
from app.core.withdrawal_kinds import WithdrawalKind
from app.kernel.refusals import Refusal as CatalogRefusal
from app.models.domain import (
    DataSource,
    IngestionJob,
    MeasurementType,
    Run,
    RunSolution,
    RunSolutionAddition,
    RunSolutionLine,
    RunVolumeSource,
    Sample,
    SourceProfileRevision,
    Unit,
)
from app.schemas.run_solutions import (
    AdditionDeclare,
    RunSolutionDeclare,
    SpeciesLineDeclaration,
)
from app.services.balance.run_facts.facts import RunFacts, SolutionFacts
from app.services.balance.run_facts.terms import (
    AddedSpecies,
    SampleFacts,
    added_species,
    addition_amount,
    sample_withdrawals,
)
from app.services.run_calibrations import read_calibrations
from app.services.run_opening_amounts import run_opening_context
from app.services.run_volume_sources import volume_declaration
from app.services.solution_recipes import (
    SpeciesCatalog,
    rate_units,
    recipe_catalogs,
    solution_declaration,
    solution_not_built,
)
from app.services.solution_strengths import SolutionRefused, solution_strengths
from app.services.species import parts_of
from app.services.unit_conversion import conversion_coefficients
from app.services.unit_resolution import UnitResolver, load_unit_resolver


def _load_solutions(db: Session, run_id: UUID) -> tuple[SolutionFacts, ...]:
    rows = db.scalars(
        select(RunSolution)
        .where(RunSolution.run_id == run_id)
        .options(
            joinedload(RunSolution.channel),
            selectinload(RunSolution.lines).joinedload(RunSolutionLine.unit),
            selectinload(RunSolution.additions).joinedload(RunSolutionAddition.unit),
        )
        .order_by(RunSolution.name)
    ).all()
    if not rows:
        return ()
    recipes = {row.id: solution_declaration(row) for row in rows}
    resolver = load_unit_resolver(db)
    units, catalog = recipe_catalogs(db, recipes, resolver)
    for symbol in ("g", "L"):
        unit = resolver.resolve(symbol).unit
        assert unit is not None
        units[symbol] = unit
    units.update({item.unit.symbol: item.unit for row in rows for item in row.additions})
    solutions = []
    for row in rows:
        additions = tuple(
            AdditionDeclare(
                time_hours=item.time_hours,
                kind=item.kind,
                amount=item.amount,
                unit=item.unit.symbol,
            )
            for item in row.additions
        )
        solutions.append(_build_solution(db, row, recipes, units, catalog, resolver, additions))
    return tuple(solutions)


def _build_solution(
    db: Session,
    row: RunSolution,
    recipes: Mapping[UUID, RunSolutionDeclare],
    units: Mapping[str, Unit],
    catalog: SpeciesCatalog,
    resolver: UnitResolver,
    additions: tuple[AdditionDeclare, ...],
) -> SolutionFacts:
    metric = row.channel
    kind = metric.quantity_kind if metric is not None else None
    conversion = None
    codes: frozenset[str] = frozenset()
    added = AddedSpecies({}, {})
    amounts: tuple[tuple[float, float, bool], ...] = ()
    try:
        amounts = tuple(
            (item.time_hours, *addition_amount(row.name, item, units))
            for item in additions
            if item.effective_kind == "addition"
        )
        rate = FEED_RATES.get(kind) if kind is not None else None
        if rate is not None and metric is not None:
            pair = rate_units(resolver, metric.default_unit_id, rate.unit)
            if pair is None:
                raise SolutionRefused(
                    "solution_rate_unit_invalid",
                    f"The rate channel for {row.name!r} needs a unit convertible to {rate.unit}",
                    solution=row.name,
                )
            conversion = conversion_coefficients(*pair)
        strength = solution_strengths(row.id, recipes, units, catalog)
        added = added_species({row.name: additions}, {row.name: strength}, units)
    except (SolutionRefused, CatalogRefusal) as error:
        strength = solution_not_built(error)
        codes = _recipe_species(db, row.id, recipes)
    return SolutionFacts(
        row.id, recipes[row.id], strength, kind, conversion, added, codes, additions, amounts
    )


def _recipe_species(
    db: Session, solution_id: UUID, recipes: Mapping[UUID, RunSolutionDeclare]
) -> frozenset[str]:
    pending = {solution_id}
    visited: set[UUID] = set()
    species: set[str] = set()
    while pending:
        current = pending.pop()
        visited.add(current)
        recipe = recipes.get(current)
        if recipe is None:
            continue
        for line in recipe.lines:
            if isinstance(line, SpeciesLineDeclaration):
                species.add(line.species)
            elif line.solution_id not in visited:
                pending.add(line.solution_id)
    return frozenset(species | {part for code in species for part, _ in parts_of(db, code)})


def volume_sample_order(
    db: Session, generations: Collection[UUID]
) -> tuple[SampleOrder | None, tuple[UUID, ...]]:
    """Read the common order and profile revisions of the admitted volume generations."""
    generation_pin = IngestionJob.step_details["published_profile_revision_id"].astext
    revision_id = func.coalesce(
        cast(generation_pin, SqlUUID), DataSource.source_profile_revision_id
    )
    rows = db.execute(
        select(revision_id, cast(SourceProfileRevision.body, JSONB)["sample_order"].astext)
        .select_from(IngestionJob)
        .outerjoin(DataSource, DataSource.id == IngestionJob.data_source_id)
        .outerjoin(SourceProfileRevision, SourceProfileRevision.id == revision_id)
        .where(IngestionJob.id.in_(generations))
        .distinct()
    ).all()
    orders = {order for _, order in rows}
    order = next(iter(orders)) if len(orders) == 1 else None
    return (
        SampleOrder(order) if order is not None else None,
        tuple(sorted(revision for revision, _ in rows if revision is not None)),
    )


def read_run_facts(db: Session, run_id: UUID) -> RunFacts:
    """Read the run's declarations and events before choosing its volume acquisition."""
    run = db.get_one(Run, run_id)
    row = db.scalar(select(RunVolumeSource).where(RunVolumeSource.run_id == run_id))
    declaration = volume_declaration(row) if row is not None else None
    density_metric = None
    if declaration is not None and declaration.gas_and_evaporation == "not_counted":
        density_metric = db.scalar(
            select(MeasurementType.id).where(
                MeasurementType.code == "broth_density", MeasurementType.quantity_kind == "density"
            )
        )
    samples = db.scalars(select(Sample).where(Sample.run_id == run_id).order_by(Sample.id)).all()
    return RunFacts(
        opening=run_opening_context(db, run_id),
        volume=declaration,
        withdrawals=sample_withdrawals(samples, has_sampled_volume=False),
        channel_withdrawals=sample_withdrawals(samples, has_sampled_volume=True),
        sample_hours=frozenset(
            s.sample_time_hours for s in samples if s.sample_time_hours is not None
        ),
        broth_density_metric_id=density_metric,
        solutions=_load_solutions(db, run_id),
        calibrations={
            calibration.metric.id: calibration
            for calibration in read_calibrations(db, run.workspace_id, run_id).calibrations
        },
        operation_mode=run.operation_mode,
        samples=tuple(
            SampleFacts(
                s.id,
                s.sample_code,
                s.sample_time_hours,
                s.volume_ml,
                WithdrawalKind(s.withdrawal_kind),
            )
            for s in samples
        ),
    )
