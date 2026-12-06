"""Turning a run's stored data into the inputs of a reactor balance (``reactor_record``)."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from math import isfinite, isinf
from operator import itemgetter
from uuid import UUID

from sqlalchemy import cast, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as SqlUUID
from sqlalchemy.orm import Session

from app.core.quality import classify_reading
from app.core.sample_order import (
    DEFAULT_SAMPLE_ORDER,
    SAMPLE_ORDER_DEFAULT_RULE,
    SAMPLE_ORDER_DEFAULT_VERSION,
    SampleOrder,
)
from app.core.withdrawal_kinds import HARVEST_KINDS, WithdrawalKind
from app.kernel.refusals import CodedError
from app.models.domain import (
    DataSource,
    IngestionJob,
    Measurement,
    RunVolumeSource,
    Sample,
    SourceProfileRevision,
    Unit,
)
from app.schemas.run_calibrations import RunCalibrationRead
from app.schemas.run_solutions import AdditionDeclare, AdditionKind, RunSolutionDeclare
from app.schemas.run_volumes import (
    DensityFromConstant,
    DensityFromSeries,
    DensityFromValue,
    RunVolumeSourceDeclare,
)
from app.services.reactor_reading import knots, linear
from app.services.reactor_record import (
    ControllerVolume,
    Density,
    DensityConstant,
    DensitySeries,
    DensityValue,
    MeasuredVolume,
    Pairs,
    ReactorRecord,
    ReconstructedVolume,
    SampleOrderAssumption,
    Series,
    VolumeReading,
    WeightOverDensity,
    WithdrawalSource,
    WorkingVolume,
)
from app.services.run_opening_amounts import run_opening_context
from app.services.run_volume_sources import volume_declaration
from app.services.scientific_methods import (
    ObservationAccounting,
    RateObservationAccounting,
    ReasonCode,
    ResolvedAcquisition,
    RunEvaluationInput,
    Unresolved,
)
from app.services.solution_strengths import (
    SOLUTION_DELIVERIES_DISJOINT,
    SOLUTION_DENSITY_MISSING,
    SOLUTION_UNIT_NOT_AMOUNT,
    SolutionRefused,
    Strengths,
)
from app.services.unit_conversion import conversion_root, normalize_value

BOTTLE_REVERSAL = "bottle_reversal"

_ML_PER_L = 1000.0


def classify_balance_observations(
    run_input: RunEvaluationInput,
    quality: frozenset[str],
    bounds: tuple[float, float],
    *,
    online: bool,
    logged: bool,
) -> tuple[ObservationAccounting, list[tuple[float, float]]]:
    """Bucket one input's observations and return the points the balance reads.

    An online input keeps the readings that bracket the window's bounds as well as those
    inside it. A logged input's points include those that are not positive, so the balance
    can tell too few observations from too few positive ones.
    """
    acquisition = run_input.acquisition
    assert isinstance(acquisition, ResolvedAcquisition), "checked by input_context_reason"
    counts = dict.fromkeys(RateObservationAccounting.__dataclass_fields__, 0)
    timed: list[tuple[float, float]] = []
    for observation in run_input.observations:
        if observation.acquisition_id != acquisition.acquisition_id:
            raise ValueError(
                f"observation {observation.origin_id} belongs to acquisition "
                f"{observation.acquisition_id}, not the resolved {acquisition.acquisition_id}"
            )
        value, time = observation.value, observation.time_hours
        if observation.quality not in quality:
            counts["quality_excluded"] += 1
        elif value is None or classify_reading(value) == "missing":
            counts["missing_value"] += 1
        elif time is None:
            counts["untimed"] += 1
        else:
            timed.append((time, value))
    low, high = bounds
    if online:
        low = max((time for time, _ in timed if time <= low), default=low)
        high = min((time for time, _ in timed if time >= high), default=high)
    points: list[tuple[float, float]] = []
    for time, value in timed:
        if not low <= time <= high:
            counts["outside_window"] += 1
        elif isinf(value):
            counts["non_finite"] += 1
        else:
            counts["nonpositive" if logged and value <= 0 else "included"] += 1
            points.append((time, value))
    if logged:
        return RateObservationAccounting(**counts), points
    del counts["nonpositive"]
    return ObservationAccounting(**counts), points


def optical_density_stand_downs(
    pairs: Mapping[str, str], inputs: Mapping[str, RunEvaluationInput]
) -> frozenset[str]:
    """Choose which named inputs to skip, preferring a dry weight acquisition."""
    skipped: set[str] = set()
    for optical_density, concentration in pairs.items():
        if optical_density in inputs and concentration in inputs:
            acquisition = inputs[concentration].acquisition
            if (
                isinstance(acquisition, Unresolved)
                and acquisition.reason is ReasonCode.ACQUISITION_NONE_ELIGIBLE
            ):
                skipped.add(concentration)
            else:
                skipped.add(optical_density)
    return frozenset(skipped)


def biomass_from_optical_density(
    points: Sequence[tuple[float, float]], calibration: RunCalibrationRead
) -> list[tuple[float, float]]:
    """Convert optical density to grams of dry weight per liter of broth."""
    return [(time, value * calibration.g_per_l_per_unit) for time, value in points]


@dataclass(frozen=True, slots=True)
class Withdrawals:
    """The run's analytical draws, harvests, and withdrawals lacking time or volume.

    Listed events are (hours, liters) pairs in time order. ``withdrawals`` holds the
    analytical draws when no cumulative sampling channel takes their place.
    """

    source: WithdrawalSource
    withdrawals: Pairs | None
    without_time: tuple[str, ...] = ()
    without_volume: tuple[str, ...] = ()
    harvested: Pairs = ()
    final_harvest_hours: float | None = None

    @property
    def samples_without_volume(self) -> int:
        """The number of samples that record no volume."""
        return len(self.without_volume)


def sample_withdrawals(samples: Sequence[Sample], *, has_sampled_volume: bool) -> Withdrawals:
    """Return the balance's withdrawal input from a run's samples.

    A sampled volume channel replaces the analytical rows. Harvests come from the
    recorded list, and the first timed final harvest sets the end of the run.
    """
    sampled: list[tuple[float, float]] = []
    harvested: list[tuple[float, float]] = []
    without_time: list[str] = []
    without_volume: list[str] = []
    final_times: list[float] = []
    for sample in sorted(samples, key=lambda sample: sample.sample_code):
        time, volume = sample.sample_time_hours, sample.volume_ml
        harvest = sample.withdrawal_kind in HARVEST_KINDS
        if not harvest and has_sampled_volume:
            continue
        if sample.withdrawal_kind == WithdrawalKind.FINAL_HARVEST and time is not None:
            final_times.append(time)
        if time is None:
            without_time.append(sample.sample_code)
        if volume is None:
            without_volume.append(sample.sample_code)
        if time is not None and volume is not None:
            (harvested if harvest else sampled).append((time, volume / _ML_PER_L))
    source = WithdrawalSource.CHANNEL if has_sampled_volume else WithdrawalSource.SAMPLES
    if without_time or without_volume:
        source = WithdrawalSource.NOT_SUPPLIED
    return Withdrawals(
        source,
        tuple(sorted(sampled)) if source is WithdrawalSource.SAMPLES else None,
        tuple(without_time),
        tuple(without_volume),
        tuple(sorted(harvested)) if source is not WithdrawalSource.NOT_SUPPLIED else (),
        min(final_times, default=None),
    )


def _density(
    declaration: RunVolumeSourceDeclare, channels: Mapping[UUID, Series]
) -> Density | None:
    match declaration.density:
        case DensityFromSeries(metric_id=metric_id):
            series = channels.get(metric_id)
            return None if series is None else DensitySeries(series)
        case DensityFromValue(g_per_l=g_per_l, start_hours=start, end_hours=end):
            return DensityValue(g_per_l, start, end)
        case DensityFromConstant(g_per_l=g_per_l, source=source):
            return DensityConstant(g_per_l, source)
    return None


def working_volume(
    declaration: RunVolumeSourceDeclare | None, channels: Mapping[UUID, Series]
) -> WorkingVolume | None:
    """Return the run's working volume in the form of its declared source.

    ``declaration`` is the stored one (``run_volume_sources.volume_declaration``), and
    ``channels`` holds the run's series by metric id: a volume in litres, a broth mass in
    grams and a density in g/L. A run that declares no source, or that lacks the channel
    its declaration or its density series names, has no volume. A gassed level, a density
    that does not cover a time and a density at or below zero reach the balance, which
    refuses them.
    """
    if declaration is None:
        return None
    series = channels.get(declaration.metric_id)
    if series is None:
        return None
    match declaration.source:
        case "measured":
            return MeasuredVolume(series, VolumeReading(declaration.reading))
        case "controller":
            return ControllerVolume(series)
        case "reconstructed":
            return ReconstructedVolume(series)
    density = _density(declaration, channels)
    return None if density is None else WeightOverDensity(series, density)


def _volume_sample_order(db: Session, run_id: UUID, metric_id: UUID) -> SampleOrder | None:
    generation_pin = IngestionJob.step_details["published_profile_revision_id"].astext
    revision_id = func.coalesce(
        cast(generation_pin, SqlUUID), DataSource.source_profile_revision_id
    )
    orders = db.scalars(
        select(cast(SourceProfileRevision.body, JSONB)["sample_order"].astext)
        .select_from(Measurement)
        .outerjoin(IngestionJob, IngestionJob.id == Measurement.ingestion_job_id)
        .outerjoin(DataSource, DataSource.id == IngestionJob.data_source_id)
        .outerjoin(SourceProfileRevision, SourceProfileRevision.id == revision_id)
        .where(
            Measurement.run_id == run_id,
            Measurement.measurement_type_id == metric_id,
            Measurement.value_numeric.is_not(None),
        )
        .distinct()
    ).all()
    return SampleOrder(orders[0]) if len(orders) == 1 and orders[0] is not None else None


def with_run_balance_inputs(
    db: Session,
    run_id: UUID,
    record: ReactorRecord,
    channels: Mapping[UUID, Series],
    *,
    assay_origins: Mapping[str, Mapping[float, str]],
) -> ReactorRecord:
    """Apply a run's stored volume, withdrawals, sample order and opening context.

    The caller supplies canonical channels and species inputs, with the origins of their
    admitted assays. The volume readings' published generations identify their profiles.
    If they do not establish a common declaration, record the assumption once for the run.
    """
    row = db.scalar(select(RunVolumeSource).where(RunVolumeSource.run_id == run_id))
    declaration = volume_declaration(row) if row is not None else None
    samples = db.scalars(select(Sample).where(Sample.run_id == run_id)).all()
    withdrawals = sample_withdrawals(
        samples, has_sampled_volume=record.sampled_volume_l is not None
    )
    order = None
    note = None
    if declaration is not None and (series := channels.get(declaration.metric_id)) is not None:
        order = _volume_sample_order(db, run_id, declaration.metric_id)
        if order is None:
            count = len(set(series.times_hours).intersection(s.sample_time_hours for s in samples))
            if count:
                note = SampleOrderAssumption(
                    coincident_sample_times=count,
                    rule_id=SAMPLE_ORDER_DEFAULT_RULE,
                    rule_version=SAMPLE_ORDER_DEFAULT_VERSION,
                )
    return replace(
        record,
        volume=working_volume(declaration, channels),
        withdrawals=withdrawals.withdrawals,
        harvested=withdrawals.harvested,
        final_harvest_hours=withdrawals.final_harvest_hours,
        sample_order=order or DEFAULT_SAMPLE_ORDER,
        sample_order_assumption=note,
        opening=replace(
            run_opening_context(db, run_id, record.delivered_g.keys()), assay_origins=assay_origins
        ),
    )


class BottleReversal(CodedError, ValueError):
    """A bottle gained at least the stated resolution between declared changes."""

    def __init__(self, solution: str, time_hours: float, size_g: float) -> None:
        super().__init__(
            f"Bottle scale for {solution!r} gained {size_g:g} g at {time_hours:g} h",
            code=BOTTLE_REVERSAL,
            context={"solution": solution, "time_hours": time_hours, "size_g": size_g},
        )


def bottle_delivered(
    readings_g: Series, *, change_hours: Sequence[float], resolution_g: float, solution: str
) -> Series:
    """Count grams lost by the bottles, using the ordered change times and stated resolution."""
    if not isfinite(resolution_g) or resolution_g <= 0:
        raise ValueError(f"Bottle scale for {solution!r} needs a positive, finite resolution")
    if not readings_g.values:
        return readings_g

    first = lowest = readings_g.values[0]
    offset = 0.0
    applied_changes = 0
    amounts: list[float] = []
    for time, weight in zip(readings_g.times_hours, readings_g.values, strict=True):
        reached_changes = bisect_right(change_hours, time, lo=applied_changes)
        if reached_changes > applied_changes:
            applied_changes = reached_changes
            if amounts:
                offset = amounts[-1]
            first = lowest = weight
        reversal = weight - lowest
        if reversal >= resolution_g:
            raise BottleReversal(solution, time, reversal)
        lowest = min(lowest, weight)
        amounts.append(offset + (first - lowest))
    return Series(readings_g.times_hours, amounts)


@dataclass(frozen=True, slots=True)
class Delivery:
    """A named solution's cumulative delivery, in grams when weighed or liters when pumped."""

    solution: str
    amount: Series
    weighed: bool


def delivery(declaration: RunSolutionDeclare, kind: str, series: Series) -> Delivery:
    """Build delivery from a channel read in grams for scales or liters for pumps."""
    match kind:
        case "cumulative_mass_delivered":
            return Delivery(declaration.name, series, True)
        case "cumulative_volume_delivered":
            return Delivery(declaration.name, series, False)
        case "bottle_mass":
            bottle = declaration.bottle
            if bottle is None:
                raise ValueError(f"Bottle scale for {declaration.name!r} needs a stated resolution")
            amount = bottle_delivered(
                series,
                change_hours=bottle.change_hours,
                resolution_g=bottle.resolution_g,
                solution=declaration.name,
            )
            return Delivery(declaration.name, amount, True)
    raise ValueError(f"{kind!r} is not a delivery channel kind for {declaration.name!r}")


def strengths_on_basis(solution: str, weighed: bool, recipe: Strengths) -> Mapping[str, float]:
    """Return grams of species per gram of weighed solution or per liter of solution."""
    mass, volume = recipe.per_gram, recipe.per_liter
    same, other = (mass, volume) if weighed else (volume, mass)
    if not other:
        return same
    density = recipe.density
    if density is None:
        raise SolutionRefused(
            SOLUTION_DENSITY_MISSING,
            f"Delivery of {solution!r} needs its density to convert between mass and volume",
            solution=solution,
        )
    combined = dict(same)
    for species, strength in other.items():
        converted = strength / density.g_per_l if weighed else strength * density.g_per_l
        combined[species] = same.get(species, 0.0) + converted
    return combined


def _sum_deliveries(species: str, contributions: Sequence[tuple[Delivery, float]]) -> Series:
    if len(contributions) == 1:
        item, strength = contributions[0]
        return Series(item.amount.times_hours, [strength * value for value in item.amount.values])

    clocks = [item.amount.times_hours for item, _ in contributions]
    if all(clocks):
        start = max(clock[0] for clock in clocks)
        end = min(clock[-1] for clock in clocks)
        if start <= end:
            times = [start] if start == end else knots(start, end, *clocks)
            return Series(
                times,
                [
                    sum(linear(item.amount, time) * strength for item, strength in contributions)
                    for time in times
                ],
            )
    names = [item.solution for item, _ in contributions]
    raise SolutionRefused(
        SOLUTION_DELIVERIES_DISJOINT,
        f"Deliveries for {species!r} have no shared time: {', '.join(names)}",
        solution=names[0],
    )


def delivered_species(
    deliveries: Sequence[Delivery], strengths: Mapping[str, Strengths]
) -> dict[str, Series]:
    """Return cumulative grams per species, summing its deliveries on their shared span."""
    by_species: defaultdict[str, list[tuple[Delivery, float]]] = defaultdict(list)
    for item in deliveries:
        recipe = strengths_on_basis(item.solution, item.weighed, strengths[item.solution])
        for species, strength in recipe.items():
            by_species[species].append((item, strength))
    return {species: _sum_deliveries(species, parts) for species, parts in by_species.items()}


def amount_basis(unit: Unit) -> bool | None:
    """Identify weighed amounts as true and volumetric amounts as false."""
    return {"kg": True, "L": False}.get(conversion_root(unit).symbol)


@dataclass(frozen=True, slots=True)
class AddedSpecies:
    """Species masses from stated deliveries, split by their declared kind."""

    charges_g: Mapping[str, Pairs]
    delivered_g: Mapping[str, Pairs]


def added_species(
    additions: Mapping[str, Sequence[AdditionDeclare]],
    strengths: Mapping[str, Strengths],
    units: Mapping[str, Unit],
) -> AddedSpecies:
    """Return opening charges and in-run additions as elapsed-hour and gram pairs."""
    by_kind: dict[AdditionKind, defaultdict[str, list[tuple[float, float]]]] = {
        "initial_charge": defaultdict(list),
        "addition": defaultdict(list),
    }
    for solution, entries in additions.items():
        for addition in entries:
            unit = units[addition.unit]
            weighed = amount_basis(unit)
            if weighed is None:
                raise SolutionRefused(
                    SOLUTION_UNIT_NOT_AMOUNT,
                    f"{addition.unit!r} is not a unit of mass or volume",
                    solution=solution,
                )
            amount = normalize_value(addition.amount, unit, units["g" if weighed else "L"])
            assert amount is not None
            for species, strength in strengths_on_basis(
                solution, weighed, strengths[solution]
            ).items():
                by_kind[addition.effective_kind][species].append(
                    (addition.time_hours, strength * amount)
                )
    ordered = {
        kind: {
            species: tuple(sorted(pairs, key=itemgetter(0))) for species, pairs in masses.items()
        }
        for kind, masses in by_kind.items()
    }
    return AddedSpecies(charges_g=ordered["initial_charge"], delivered_g=ordered["addition"])
