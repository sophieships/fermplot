"""Build reactor balance inputs from a run's stored declarations and admitted channels."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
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
from app.models.domain import (
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementType,
    RunSolution,
    RunSolutionLine,
    RunVolumeSource,
    Sample,
    SourceProfileRevision,
)
from app.services.reactor_gas_record import GasTotals
from app.services.reactor_inputs import (
    Delivery,
    delivered_species,
    delivery,
    sample_withdrawals,
)
from app.services.reactor_record import (
    RateDelivery,
    RateDeliveryEvidence,
    ReactorRecord,
    SampleOrderAssumption,
    Series,
)
from app.services.reactor_refusals import Channel, Refusal, RefusalReason
from app.services.reactor_vessel import BalanceRefused
from app.services.reactor_volume_inputs import working_volume
from app.services.run_opening_amounts import run_opening_context
from app.services.run_volume_sources import volume_declaration
from app.services.solution_recipes import rate_units, recipe_catalogs, solution_declaration
from app.services.solution_strengths import SolutionRefused, Strengths, solution_strengths
from app.services.unit_conversion import normalize_value
from app.services.unit_resolution import load_unit_resolver


def _rate_deliveries(
    db: Session,
    run_id: UUID,
    record: ReactorRecord,
    channels: Mapping[UUID, Series],
    gap: float,
) -> dict[str, RateDelivery]:
    rows = db.scalars(
        select(RunSolution)
        .where(RunSolution.run_id == run_id)
        .options(
            joinedload(RunSolution.channel),
            selectinload(RunSolution.lines).joinedload(RunSolutionLine.unit),
        )
        .order_by(RunSolution.name)
    ).all()
    rates = [
        row
        for row in rows
        if row.rate_basis is not None
        or (row.channel is not None and row.channel.quantity_kind in FEED_RATES)
    ]
    if not rates:
        return {}
    recipes = {row.id: solution_declaration(row) for row in rows}
    resolver = load_unit_resolver(db)
    units, catalog = recipe_catalogs(db, recipes, resolver)
    deliveries: list[Delivery] = []
    strengths: dict[str, Strengths] = {}
    evidence: defaultdict[str, list[RateDeliveryEvidence]] = defaultdict(list)
    for row in rates:
        metric = row.channel
        kind = metric.quantity_kind if metric is not None else None
        rate = FEED_RATES.get(kind) if kind is not None else None
        if metric is None or rate is None or kind is None:
            raise SolutionRefused(
                "solution_rate_channel_invalid",
                f"The rate channel for {row.name!r} needs a feed rate quantity kind",
                solution=row.name,
            )
        conversion = rate_units(resolver, metric.default_unit_id, rate.unit)
        if conversion is None:
            raise SolutionRefused(
                "solution_rate_unit_invalid",
                f"The rate channel for {row.name!r} needs a unit convertible to {rate.unit}",
                solution=row.name,
            )
        series = channels.get(metric.id)
        if series is None or not series.times_hours:
            raise BalanceRefused(
                Refusal(RefusalReason.NO_ONLINE_BRACKET, Channel.DELIVERED, solution=row.name)
            )
        values = []
        for value in series.values:
            normalized = normalize_value(value, *conversion)
            assert normalized is not None
            values.append(normalized)
        item = delivery(
            recipes[row.id],
            kind,
            Series(series.times_hours, values),
            record=record,
            max_bracket_gap_hours=gap,
        )
        built = solution_strengths(row.id, recipes, units, catalog)
        deliveries.append(item)
        strengths[row.name] = built
        assert item.rate_evidence is not None
        for species in built.per_gram.keys() | built.per_liter.keys():
            evidence[species].append(item.rate_evidence)
    return {
        species: RateDelivery(grams, tuple(evidence[species]))
        for species, grams in delivered_species(deliveries, strengths).items()
    }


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
    max_bracket_gap_hours: float,
    gas_totals: GasTotals | None = None,
) -> ReactorRecord | Refusal:
    """Apply a run's stored volume, rate deliveries, withdrawals and opening context.

    The caller supplies channels in their metric units for feed rates and in calculation
    units for volume readings, plus species inputs and the origins of admitted assays.
    The profiles of the volume readings determine sample order when they agree.
    """
    row = db.scalar(select(RunVolumeSource).where(RunVolumeSource.run_id == run_id))
    declaration = volume_declaration(row) if row is not None else None
    broth_density = None
    if declaration is not None and declaration.gas_and_evaporation == "not_counted" and gas_totals:
        density_metric = db.scalar(
            select(MeasurementType.id).where(
                MeasurementType.code == "broth_density", MeasurementType.quantity_kind == "density"
            )
        )
        if density_metric is not None:
            broth_density = channels.get(density_metric)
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
    opening = run_opening_context(
        db, run_id, record.delivered_g.keys() | record.concentrations_g_per_l.keys()
    )
    record = replace(
        record,
        volume=working_volume(
            declaration, channels, gas_totals=gas_totals, broth_density=broth_density
        ),
        withdrawals=withdrawals.withdrawals,
        harvested=withdrawals.harvested,
        final_harvest_hours=withdrawals.final_harvest_hours,
        sample_order=order or DEFAULT_SAMPLE_ORDER,
        sample_order_assumption=note,
        opening=replace(opening, assay_origins=assay_origins),
    )
    try:
        rates = _rate_deliveries(db, run_id, record, channels, max_bracket_gap_hours)
    except BalanceRefused as error:
        return replace(error.refusal, run_id=run_id)
    return replace(record, rate_deliveries=rates)
