"""Apply detached run facts and admitted channels to reactor records."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from uuid import UUID

from app.core.feed_rates import FEED_RATES
from app.core.sample_order import (
    DEFAULT_SAMPLE_ORDER,
    SAMPLE_ORDER_DEFAULT_RULE,
    SAMPLE_ORDER_DEFAULT_VERSION,
    SampleOrder,
)
from app.core.withdrawal_kinds import HARVEST_KINDS
from app.schemas.run_calibrations import RunCalibrationRead
from app.schemas.run_solutions import (
    AdditionDeclare,
    RunSolutionDeclare,
    SolutionNotBuilt,
)
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.services.balance.kernel import (
    BalanceRefused,
    Channel,
    GasTotals,
    OpeningContext,
    Pairs,
    ReactorRecord,
    Refusal,
    RefusalReason,
    SampleOrderAssumption,
    Series,
    SolutionDelivery,
    WithdrawalSource,
    event_in_window,
)
from app.services.balance.run_facts.terms import (
    AddedSpecies,
    BottleReversal,
    Delivery,
    SampleFacts,
    Withdrawals,
    delivered_species,
    delivery,
    sample_withdrawals,
)
from app.services.balance.run_facts.volume import working_volume
from app.services.solution_strengths import SolutionRefused, Strengths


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

    def order_assumption(self, samples: int, additions: int = 0) -> SampleOrderAssumption | None:
        """Identify the default used for distinct event times coincident with readings."""
        if self.sample_order is not None or not (samples or additions):
            return None
        rule_id, rule_version = self.sample_order_rule
        note = SampleOrderAssumption(
            coincident_sample_times=samples, rule_id=rule_id, rule_version=rule_version
        )
        if additions:
            note["coincident_addition_times"] = additions
        return note

    def interval_samples(self, start: float, end: float) -> tuple[SampleFacts, ...]:
        """Keep unplaceable events and those counted between the two readings."""
        order = self.sample_order or self.sample_order_default
        return tuple(
            sample
            for sample in self.samples
            if sample.sample_time_hours is None
            or event_in_window(sample.sample_time_hours, start, end, order)
        )

    def withdrawals_for(
        self, sampled_volume: Series | None, *, sample_share_end: float | None = None
    ) -> Withdrawals:
        """Keep measured pairs until the reducer establishes the actual interval.

        Productivity requires the complete analytical list for its independent
        inoculation-to-harvest sample share. A channel replaces only that list.
        """
        if not self.samples:
            return self.withdrawals if sampled_volume is None else self.channel_withdrawals
        samples = self.samples
        if sampled_volume is None:
            if sample_share_end is not None and self.opening.inoculation_hours is not None:
                draws = self.interval_samples(self.opening.inoculation_hours, sample_share_end)
            else:
                draws = tuple(
                    s
                    for s in samples
                    if s.sample_time_hours is not None and s.volume_ml is not None
                )
            samples = tuple(s for s in samples if s.withdrawal_kind in HARVEST_KINDS) + tuple(
                s for s in draws if s.withdrawal_kind not in HARVEST_KINDS
            )
        return sample_withdrawals(samples, has_sampled_volume=sampled_volume is not None)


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


def apply_vessel_facts(
    record: ReactorRecord,
    facts: RunFacts,
    channels: Mapping[UUID, Series],
    withdrawals: Withdrawals,
    *,
    gas_totals: GasTotals | None = None,
) -> ReactorRecord:
    """Apply the working volume, sampling basis, and harvest window shared by balances."""
    declaration = facts.volume
    density_id = facts.broth_density_metric_id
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
        sample_order=facts.sample_order or facts.sample_order_default,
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
    sample_share_end: float | None = None,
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
    withdrawals = facts.withdrawals_for(record.sampled_volume_l, sample_share_end=sample_share_end)
    record = apply_vessel_facts(record, facts, channels, withdrawals, gas_totals=gas_totals)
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
