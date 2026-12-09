"""Build reactor balance inputs from a run's stored declarations and admitted channels."""

from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from uuid import UUID

from sqlalchemy import cast, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as SqlUUID
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.feed_rates import FEED_RATES
from app.core.sample_order import (
    DEFAULT_SAMPLE_ORDER,
    SAMPLE_ORDER_DEFAULT_RULE,
    SAMPLE_ORDER_DEFAULT_VERSION,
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
from app.schemas.run_calibrations import RunCalibrationRead
from app.schemas.run_solutions import (
    AdditionDeclare,
    RunSolutionDeclare,
    SolutionNotBuilt,
    SpeciesLineDeclaration,
)
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.services.reactor_gas_record import GasTotals
from app.services.reactor_inputs import (
    AddedSpecies,
    BottleReversal,
    Delivery,
    SampleFacts,
    Withdrawals,
    added_species,
    addition_amount,
    delivered_species,
    delivery,
    sample_withdrawals,
)
from app.services.reactor_record import (
    OpeningContext,
    Pairs,
    ReactorRecord,
    SampleOrderAssumption,
    Series,
    SolutionDelivery,
    WithdrawalSource,
)
from app.services.reactor_refusals import Channel, Refusal, RefusalReason
from app.services.reactor_vessel import BalanceRefused
from app.services.reactor_volume_inputs import working_volume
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
from app.services.solution_strengths import SolutionRefused, Strengths, solution_strengths
from app.services.species import parts_of
from app.services.unit_conversion import conversion_coefficients
from app.services.unit_resolution import UnitResolver, load_unit_resolver


@dataclass(frozen=True, slots=True)
class SolutionFacts:
    """A declared solution, its flattened strengths and its channel or stated amounts."""

    id: UUID
    declaration: RunSolutionDeclare
    strengths: Strengths | SolutionNotBuilt
    channel_kind: str | None = None
    rate_conversion: tuple[Fraction, Fraction] | None = None
    additions: AddedSpecies = field(default_factory=lambda: AddedSpecies({}, {}))
    failed_species: frozenset[str] = frozenset()
    declared_additions: tuple[AdditionDeclare, ...] = ()
    addition_amounts: tuple[tuple[float, float, bool], ...] = ()

    @property
    def delivered_species(self) -> set[str]:
        """Return the delivered species, or the species named by a broken recipe."""
        if isinstance(self.strengths, SolutionNotBuilt):
            return set(self.failed_species)
        if self.channel_kind is None:
            return set(self.additions.delivered_g)
        return self.strengths.per_gram.keys() | self.strengths.per_liter.keys()


@dataclass(frozen=True, slots=True)
class RunFacts:
    """A run's declarations and withdrawal facts with no database-backed values."""

    opening: OpeningContext
    volume: RunVolumeSourceDeclare | None = None
    withdrawals: Withdrawals = field(
        default_factory=lambda: Withdrawals(WithdrawalSource.NOT_SUPPLIED, None)
    )
    channel_withdrawals: Withdrawals = field(
        default_factory=lambda: Withdrawals(WithdrawalSource.CHANNEL, None)
    )
    sample_hours: frozenset[float] = frozenset()
    sample_order: SampleOrder | None = None
    broth_density_metric_id: UUID | None = None
    solutions: tuple[SolutionFacts, ...] = ()
    calibrations: Mapping[UUID, RunCalibrationRead] = field(default_factory=dict)
    operation_mode: str | None = None
    samples: tuple[SampleFacts, ...] = ()
    sample_order_profiles: tuple[UUID, ...] = ()
    sample_order_default: SampleOrder = DEFAULT_SAMPLE_ORDER
    sample_order_rule: tuple[str, int] = (SAMPLE_ORDER_DEFAULT_RULE, SAMPLE_ORDER_DEFAULT_VERSION)

    def check_run(self, run_id: UUID) -> None:
        """Reject applying the facts to inputs of another run."""
        if self.opening.run_id != run_id:
            raise ValueError("the run facts belong to another run")

    def withdrawals_for(
        self, sampled_volume: Series | None, *, require_complete_harvests: bool = True
    ) -> Withdrawals:
        """Return the withdrawal facts for the admitted sampling basis."""
        if not require_complete_harvests and self.samples:
            return sample_withdrawals(
                self.samples,
                has_sampled_volume=sampled_volume is not None,
                require_complete_harvests=False,
            )
        return self.withdrawals if sampled_volume is None else self.channel_withdrawals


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


def solution_delivery(
    solution: SolutionFacts,
    record: ReactorRecord,
    channels: Mapping[UUID, Series],
    gap: float,
) -> Delivery:
    """Resolve a declared solution's channel to cumulative grams or liters."""
    declaration, kind = solution.declaration, solution.channel_kind
    assert declaration.channel_metric_id is not None and kind is not None
    series = channels.get(declaration.channel_metric_id)
    if series is None or not series.times_hours:
        raise BalanceRefused(
            Refusal(
                RefusalReason.NO_ONLINE_BRACKET,
                Channel.DELIVERED,
                solution=f"solutions.{declaration.name}",
            )
        )
    if kind in FEED_RATES:
        if solution.rate_conversion is None:
            assert isinstance(solution.strengths, SolutionNotBuilt)
            raise BalanceRefused(
                Refusal(
                    solution.strengths.code,
                    Channel.DELIVERED,
                    solution=f"solutions.{declaration.name}",
                )
            )
        factor, offset = solution.rate_conversion
        series = Series(
            series.times_hours,
            [float(Fraction(value) * factor + offset) for value in series.values],
        )
    return delivery(
        declaration,
        kind,
        series,
        record=record,
        max_bracket_gap_hours=gap,
    )


def _solution_deliveries(
    solutions: tuple[SolutionFacts, ...],
    record: ReactorRecord,
    channels: Mapping[UUID, Series],
    species: set[str],
    gap: float,
) -> dict[str, SolutionDelivery]:
    deliveries: list[Delivery] = []
    strengths: dict[str, Strengths] = {}
    for solution in solutions:
        declaration, kind = solution.declaration, solution.channel_kind
        codes = solution.delivered_species
        strength = solution.strengths
        if (
            kind is None
            or isinstance(strength, SolutionNotBuilt)
            or (codes and not codes & species)
        ):
            continue
        item = solution_delivery(solution, record, channels, gap)
        deliveries.append(item)
        strengths[declaration.name] = replace(
            strength,
            per_gram={code: v for code, v in strength.per_gram.items() if code in species},
            per_liter={code: v for code, v in strength.per_liter.items() if code in species},
        )
    return delivered_species(deliveries, strengths)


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


def apply_vessel_facts(
    record: ReactorRecord,
    facts: RunFacts,
    channels: Mapping[UUID, Series],
    *,
    gas_totals: GasTotals | None = None,
    require_complete_harvests: bool = True,
) -> ReactorRecord:
    """Apply the working volume, sampling basis, and harvest window shared by balances."""
    declaration, order = facts.volume, facts.sample_order
    density_id = facts.broth_density_metric_id
    withdrawals = facts.withdrawals_for(
        record.sampled_volume_l, require_complete_harvests=require_complete_harvests
    )
    note = None
    if (
        order is None
        and declaration is not None
        and (series := channels.get(declaration.metric_id))
    ):
        if count := len(facts.sample_hours.intersection(series.times_hours)):
            rule_id, rule_version = facts.sample_order_rule
            note = SampleOrderAssumption(
                coincident_sample_times=count,
                rule_id=rule_id,
                rule_version=rule_version,
            )
    return replace(
        record,
        volume=working_volume(
            declaration,
            channels,
            gas_totals=gas_totals,
            broth_density=channels.get(density_id) if density_id is not None else None,
        ),
        withdrawals=withdrawals.withdrawals,
        harvested=withdrawals.harvested,
        final_harvest_hours=withdrawals.final_harvest_hours,
        sample_order=order or facts.sample_order_default,
        sample_order_assumption=note,
        operation_mode=facts.operation_mode,
    )


def apply_run_facts(
    record: ReactorRecord,
    facts: RunFacts,
    channels: Mapping[UUID, Series],
    *,
    max_bracket_gap_hours: float,
    assay_origins: Mapping[str, Mapping[float, str]] | None = None,
    species_by_role: Mapping[str, str] | None = None,
    delivery_roles: Mapping[str, str] | None = None,
    unused_species: set[str] | None = None,
    gas_totals: GasTotals | None = None,
) -> ReactorRecord | Refusal:
    """Apply the run's declarations to admitted channels and species inputs.

    Rate channels are in metric units. Amounts and volume channels are in calculation
    units. Species inputs may use role keys; their map names the corresponding species.
    """
    run_id = facts.opening.run_id
    keys = record.concentrations_g_per_l.keys() | record.delivered_g.keys() | record.sorts.keys()
    names = {key: key for key in keys} if species_by_role is None else species_by_role
    species = set(names.values())
    counted = species - (unused_species or set())
    sources: defaultdict[str, list[str]] = defaultdict(list)
    for solution in facts.solutions:
        path = f"solutions.{solution.declaration.name}"
        codes = solution.delivered_species
        if isinstance(solution.strengths, SolutionNotBuilt) and codes & counted:
            return Refusal(solution.strengths.code, Channel.DELIVERED, run_id=run_id, solution=path)
        for code in codes:
            sources[code].append(path)
    delivered = dict(record.delivered_g)
    charges: dict[str, Pairs] = dict(record.charges_g)
    for key, code in names.items():
        if code not in counted:
            continue
        if key in delivered and code in sources:
            role = (delivery_roles or {}).get(key, "delivered")
            return Refusal(
                RefusalReason.DELIVERED_TWICE,
                Channel.DELIVERED,
                code,
                run_id=run_id,
                sources=(role, *sources[code]),
            )
        added = tuple(
            pair for s in facts.solutions for pair in s.additions.delivered_g.get(code, ())
        )
        if added:
            delivered[key] = added
        initial = tuple(
            pair for s in facts.solutions for pair in s.additions.charges_g.get(code, ())
        )
        if initial:
            charges[key] = (*charges.get(key, ()), *initial)
    opening = facts.opening
    record = apply_vessel_facts(record, facts, channels, gas_totals=gas_totals)
    record = replace(
        record,
        opening=replace(
            opening,
            declarations={
                key: opening.declarations[code]
                for key, code in names.items()
                if code in opening.declarations
            },
            substrates=frozenset(key for key, code in names.items() if code in opening.substrates),
            assay_origins=assay_origins or opening.assay_origins,
        ),
        delivered_g=delivered,
        charges_g=charges,
        ignored_delivered_species=tuple(sorted(sources.keys() - species)),
    )
    try:
        deliveries = _solution_deliveries(
            facts.solutions, record, channels, counted, max_bracket_gap_hours
        )
    except BalanceRefused as error:
        return replace(error.refusal, run_id=run_id)
    except SolutionRefused as error:
        return Refusal(
            error.code, Channel.DELIVERED, run_id=run_id, solution=f"solutions.{error.solution}"
        )
    except BottleReversal as error:
        return Refusal(
            RefusalReason.BOTTLE_REVERSAL,
            Channel.DELIVERED,
            time_hours=error.time_hours,
            run_id=run_id,
            solution=f"solutions.{error.solution}",
            size_g=error.size_g,
        )
    return replace(
        record,
        solution_deliveries={
            key: deliveries[code] for key, code in names.items() if code in deliveries
        },
    )
