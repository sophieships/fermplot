"""Bounded PostgreSQL selection for plot-ready measurement series."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence
from uuid import UUID

from sqlalchemy import (
    Float,
    Integer,
    and_,
    case,
    cast,
    false,
    func,
    literal,
    null,
    or_,
    select,
    union,
)
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.core.measurement_identity import metric_code_expression, metric_filter
from app.core.quality import missing_reading_sql
from app.models.domain import (
    Measurement,
    MeasurementNormalized,
    MeasurementType,
    ProcessPhase,
    Unit,
    ValueCondition,
)
from app.schemas.auth import Principal
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import measurement_ineligibility_reason

GAP_FACTOR = 4
CADENCE_GAP = "cadence"
SOURCE_UNAVAILABLE_GAP = "source_unavailable"


SERIES_COLUMNS = (
    "run_id",
    "acquisition_id",
    "measurement_type_id",
    "measurement_type_version",
    "unit_id",
    "unit",
)
ORIGIN_COLUMNS = ("origin_source", "origin_row", "origin_column", "origin_metric")


def _phase_predicate(phase_type: str):
    relative_match = or_(
        and_(
            ProcessPhase.start_time_hours.is_(None),
            ProcessPhase.end_time_hours.is_(None),
        ),
        and_(
            Measurement.time_hours.isnot(None),
            or_(
                ProcessPhase.start_time_hours.is_(None),
                Measurement.time_hours >= ProcessPhase.start_time_hours,
            ),
            or_(
                ProcessPhase.end_time_hours.is_(None),
                Measurement.time_hours <= ProcessPhase.end_time_hours,
            ),
        ),
    )
    absolute_match = or_(
        and_(
            ProcessPhase.start_ts_utc.is_(None),
            ProcessPhase.end_ts_utc.is_(None),
        ),
        and_(
            Measurement.ts_utc.isnot(None),
            or_(
                ProcessPhase.start_ts_utc.is_(None),
                Measurement.ts_utc >= ProcessPhase.start_ts_utc,
            ),
            or_(
                ProcessPhase.end_ts_utc.is_(None),
                Measurement.ts_utc <= ProcessPhase.end_ts_utc,
            ),
        ),
    )
    return (
        select(literal(1))
        .where(
            ProcessPhase.run_id == Measurement.run_id,
            ProcessPhase.phase_type == phase_type,
            relative_match,
            absolute_match,
        )
        .exists()
    )


def _domain_filters(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str | UUID],
    metric_codes: Sequence[str] | None,
    start_hours: float | None,
    end_hours: float | None,
    phase_type: str | None,
    acquisition_ids: Sequence[UUID] | None = None,
):
    filters = [
        Measurement.run_id.in_(run_ids),
        Measurement.workspace_id == active_workspace(actor).id,
    ]
    if acquisition_ids is not None:
        filters.append(Measurement.acquisition_id.in_(acquisition_ids))
    if metric_codes is not None:
        bindable_codes = [code for code in metric_codes if "\x00" not in code]
        if bindable_codes:
            type_ids = {
                row.id
                for row in db.execute(
                    select(MeasurementType.id).where(MeasurementType.code.in_(bindable_codes))
                )
            }
            filters.append(metric_filter(bindable_codes, type_ids))
        else:
            filters.append(false())
    if start_hours is not None:
        filters.append(Measurement.time_hours >= start_hours)
    if end_hours is not None:
        filters.append(Measurement.time_hours <= end_hours)
    if phase_type is not None:
        filters.append(_phase_predicate(phase_type))
    return filters


def display_name_expression(variable_name):
    """Public display name per `measurement_metric_identity`; `nullif` mirrors `"" or next`."""
    return func.coalesce(
        func.nullif(Measurement.measurement_metadata["variable_display_name"].astext, ""),
        func.nullif(MeasurementType.name, ""),
        variable_name,
    )


def _unit_expression():
    """Unit symbol, read from measurement metadata exactly as the ORM path does."""
    return func.coalesce(Unit.symbol, Measurement.measurement_metadata["unit_symbol"].astext)


def _series_columns(relation):
    return tuple(relation.c[name] for name in SERIES_COLUMNS)


def _same_series(left, right):
    return and_(
        *(
            left.c[name] == right.c[name]
            if name in {"run_id", "acquisition_id", "measurement_type_id"}
            else left.c[name].is_not_distinct_from(right.c[name])
            for name in SERIES_COLUMNS
        )
    )


def _origin_columns():
    origin = Measurement.observation_origin
    return (
        func.coalesce(origin["data_source_id"].astext, origin["entry_id"].astext, "").label(
            "origin_source"
        ),
        case(
            (
                and_(
                    Measurement.acquisition_id.isnot(None), origin["kind"].astext == "source_cell"
                ),
                cast(origin["row_index"].astext, Integer),
            ),
            else_=0,
        ).label("origin_row"),
        func.coalesce(origin["column_name"].astext, origin["sample_id"].astext, "").label(
            "origin_column"
        ),
        func.coalesce(origin["measurement_type_id"].astext, "").label("origin_metric"),
    )


def _unavailable_expression():
    return Measurement.value_condition != ValueCondition.FINITE.value


def measurement_series_statement(filters, *, unit_fingerprints: dict[str, str]):
    """Keep native partition and origin-order columns in the shared filtered relation."""
    variable_name = metric_code_expression()
    return (
        select(
            Measurement.id.label("measurement_id"),
            Measurement.run_id.label("run_id"),
            Measurement.acquisition_id,
            Measurement.measurement_type_id,
            Measurement.measurement_type_version,
            Measurement.unit_id,
            variable_name.label("variable_name"),
            _unit_expression().label("unit"),
            MeasurementType.method.label("method"),
            MeasurementType.basis.label("basis"),
            MeasurementType.code.isnot(None).label("has_metric_code"),
            Measurement.time_hours.label("time_hours"),
            Measurement.ts_utc,
            Measurement.value_numeric.label("value_numeric"),
            _unavailable_expression().label("unavailable"),
            Measurement.quality,
            case(
                (Measurement.acquisition_id.is_(None), literal("acquisition_unresolved")),
                (MeasurementType.id.is_(None), literal("metric_identity_unresolved")),
                else_=measurement_ineligibility_reason(
                    Measurement, MeasurementNormalized, unit_fingerprints=unit_fingerprints
                ),
            ).label("ineligibility_reason"),
            *_origin_columns(),
        )
        .select_from(Measurement)
        .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
        .outerjoin(Unit, Measurement.unit_id == Unit.id)
        .outerjoin(
            MeasurementNormalized, Measurement.normalized_measurement_id == MeasurementNormalized.id
        )
        .where(*filters)
    )


BASE_POINT_COLUMNS = (
    "measurement_id",
    *SERIES_COLUMNS,
    *ORIGIN_COLUMNS,
    "variable_name",
    "time_hours",
    "original_point_count",
    "missing_absolute_count",
)
CADENCE_POINT_COLUMNS = (
    "median_interval_hours",
    "preceding_gap_count",
    "preceding_unavailable_count",
    "unavailable_count",
)


def _cadenced_cte(ordered):
    """Annotate every stored point with its series median interval and gap history."""
    interval_hours = (ordered.c.time_hours - ordered.c.previous_time_hours).label("interval_hours")
    intervals = select(ordered, interval_hours).cte("plot_measurement_intervals")
    positive_intervals = (
        select(
            *_series_columns(intervals),
            intervals.c.interval_hours,
        )
        .where(intervals.c.interval_hours > 0)
        .subquery("positive_plot_intervals")
    )
    # MATERIALIZED is load-bearing: inlined, this single-reference CTE lands its
    # percentile_cont GroupAggregate on the inner side of a nested loop and the
    # median is re-sorted once per retained row (50k loops on a dense run).
    cadence = (
        select(
            *_series_columns(positive_intervals),
            cast(
                func.percentile_cont(0.5).within_group(positive_intervals.c.interval_hours),
                Float,
            ).label("median_interval_hours"),
        )
        .group_by(
            *_series_columns(positive_intervals),
        )
        .cte("plot_series_cadence")
        .prefix_with("MATERIALIZED")
    )
    # Running count of stored gaps, so a gap between two retained points is the
    # difference of their counts. Decimation therefore cannot hide a gap, and
    # nothing has to be retained to carry the flag.
    preceding_gap_count = func.sum(
        case(
            (
                intervals.c.interval_hours > GAP_FACTOR * cadence.c.median_interval_hours,
                1,
            ),
            else_=0,
        )
    ).over(
        partition_by=_series_columns(intervals),
        order_by=intervals.c.source_rank,
    )
    return (
        select(
            intervals,
            cadence.c.median_interval_hours,
            preceding_gap_count.label("preceding_gap_count"),
        )
        .outerjoin(
            cadence,
            _same_series(cadence, intervals),
        )
        .cte("cadenced_plot_measurements")
    )


def _unavailable_counted_cte(sequence):
    """Count the unavailable observations stored before each plottable point.

    Two retained points are separated by an unavailable value exactly when their counts
    differ, so decimation cannot hide one and no unavailable row is carried further.
    """
    partition = _series_columns(sequence)
    order = (
        sequence.c.time_hours,
        *(sequence.c[name] for name in ORIGIN_COLUMNS),
        sequence.c.measurement_id,
    )
    counted = select(
        *(column for column in sequence.c if column.name != "unavailable"),
        sequence.c.unavailable,
        func.count()
        .filter(sequence.c.unavailable)
        .over(partition_by=partition, order_by=order, rows=(None, 0))
        .label("preceding_unavailable_count"),
        func.count()
        .filter(sequence.c.unavailable)
        .over(partition_by=partition)
        .label("unavailable_count"),
    ).subquery("counted_plot_observations")
    return (
        select(*(column for column in counted.c if column.name != "unavailable"))
        .where(~counted.c.unavailable)
        .cte("plot_measurements")
    )


def _gap_flagged_cte(decimated):
    """Flag each retained point that a stored gap or unavailable value separates from the next."""
    window = {
        "partition_by": _series_columns(decimated),
        "order_by": (
            decimated.c.time_hours,
            *(decimated.c[name] for name in ORIGIN_COLUMNS),
            decimated.c.measurement_id,
        ),
    }
    next_gap_count = func.lead(decimated.c.preceding_gap_count).over(**window)
    next_unavailable_count = func.lead(decimated.c.preceding_unavailable_count).over(**window)
    # The last retained point has no successor, so lead() is null and no gap
    # is claimed past the end of the series.
    cadence_break = func.coalesce(next_gap_count > decimated.c.preceding_gap_count, false())
    unavailable_break = func.coalesce(
        next_unavailable_count > decimated.c.preceding_unavailable_count, false()
    )
    return select(
        *(decimated.c[name] for name in BASE_POINT_COLUMNS),
        decimated.c.median_interval_hours,
        or_(cadence_break, unavailable_break).label("gap_after"),
        case(
            (unavailable_break, literal(SOURCE_UNAVAILABLE_GAP)),
            (cadence_break, literal(CADENCE_GAP)),
            else_=null(),
        ).label("gap_reason"),
        case(
            (
                and_(
                    next_unavailable_count.is_(None),
                    decimated.c.unavailable_count > decimated.c.preceding_unavailable_count,
                ),
                literal(SOURCE_UNAVAILABLE_GAP),
            ),
            else_=null(),
        ).label("terminal_gap_reason"),
    ).cte("retained_plot_measurements")


def retained_cte(filtered, max_points: int, *, with_cadence: bool = True):
    """Select the exact retained measurement IDs from the shared filtered relation.

    `with_cadence` adds `median_interval_hours`, `gap_after` and the gap reasons to
    the retained rows. The run-summary sparkline publishes neither and reads a page of runs in
    one statement, so it opts out rather than pay for the median.
    """
    eligible = and_(
        filtered.c.ineligibility_reason.is_(None),
        filtered.c.variable_name.isnot(None),
        filtered.c.time_hours.isnot(None),
    )
    usable = ~missing_reading_sql(filtered.c.value_numeric)
    point_values = (
        filtered.c.measurement_id,
        *_series_columns(filtered),
        *(filtered.c[name] for name in ORIGIN_COLUMNS),
        filtered.c.variable_name,
        filtered.c.time_hours,
        filtered.c.ts_utc,
        filtered.c.value_numeric,
    )
    if with_cadence:
        plottable = _unavailable_counted_cte(
            select(*point_values, filtered.c.unavailable)
            .where(eligible, or_(usable, filtered.c.unavailable))
            .subquery("plot_observation_sequence")
        )
    else:
        plottable = select(*point_values).where(eligible, usable).cte("plot_measurements")
    series_partition = _series_columns(plottable)
    source_order = (
        plottable.c.time_hours,
        *(plottable.c[name] for name in ORIGIN_COLUMNS),
        plottable.c.measurement_id,
    )
    ordered = select(
        plottable,
        func.row_number()
        .over(partition_by=series_partition, order_by=source_order)
        .label("source_rank"),
        func.count().over(partition_by=series_partition).label("original_point_count"),
        func.count()
        .filter(plottable.c.ts_utc.is_(None))
        .over(partition_by=series_partition)
        .label("missing_absolute_count"),
        # Shares the window sort with the rank above; a later CTE would resort.
        *(
            (
                func.lag(plottable.c.time_hours)
                .over(partition_by=series_partition, order_by=source_order)
                .label("previous_time_hours"),
            )
            if with_cadence
            else ()
        ),
    ).cte("ordered_plot_measurements")

    points = _cadenced_cte(ordered) if with_cadence else ordered
    point_columns = BASE_POINT_COLUMNS + (CADENCE_POINT_COLUMNS if with_cadence else ())

    bucket_count = (max_points - 2) // 2
    retained_branches = [
        select(*(points.c[name] for name in point_columns)).where(
            points.c.original_point_count <= max_points
        ),
        select(*(points.c[name] for name in point_columns)).where(
            points.c.original_point_count > max_points,
            or_(
                points.c.source_rank == 1,
                points.c.source_rank == points.c.original_point_count,
            ),
        ),
    ]
    if bucket_count:
        interior_count = points.c.original_point_count - 2
        bucket = (
            ((points.c.source_rank - 1) * bucket_count + interior_count - 1) // interior_count - 1
        ).label("bucket")
        bucketed = (
            select(points, bucket)
            .where(
                points.c.original_point_count > max_points,
                points.c.source_rank > 1,
                points.c.source_rank < points.c.original_point_count,
            )
            .cte("bucketed_plot_measurements")
        )
        bucket_partition = (
            *_series_columns(bucketed),
            bucketed.c.bucket,
        )
        ranked = select(
            bucketed,
            func.row_number()
            .over(
                partition_by=bucket_partition,
                order_by=(bucketed.c.value_numeric, bucketed.c.source_rank),
            )
            .label("min_rank"),
            func.row_number()
            .over(
                partition_by=bucket_partition,
                order_by=(bucketed.c.value_numeric.desc(), bucketed.c.source_rank),
            )
            .label("max_rank"),
        ).cte("ranked_plot_measurements")
        retained_branches.append(
            select(*(ranked.c[name] for name in point_columns)).where(
                or_(ranked.c.min_rank == 1, ranked.c.max_rank == 1)
            )
        )
    if not with_cadence:
        return union(*retained_branches).cte("retained_plot_measurements")
    decimated = union(*retained_branches).cte("decimated_plot_measurements")
    return _gap_flagged_cte(decimated)


@dataclass(frozen=True)
class DiscoveredSeriesCounts:
    """Native partitions and capped point bounds taken without transferring observations."""

    discovered_series: int
    eligible_observations: int
    observation_ceiling: int
    series_ceiling: int
    retained_point_bound: int | None

    @property
    def observations_over_ceiling(self) -> bool:
        """Report whether the capped count reached its ceiling instead of a total."""
        return self.eligible_observations > self.observation_ceiling

    @property
    def series_over_ceiling(self) -> bool:
        """Report whether more native series exist than the selection may return."""
        return self.discovered_series > self.series_ceiling


def count_discovered_series(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str | UUID],
    observation_ceiling: int,
    series_ceiling: int,
    point_budget: int,
    metric_codes: Sequence[str] | None = None,
    acquisition_ids: Sequence[UUID] | None = None,
    start_hours: float | None = None,
    end_hours: float | None = None,
    phase_type: str | None = None,
) -> DiscoveredSeriesCounts:
    """Count the discovered native series and bound the points they could retain.

    Both counts stop one step past their ceiling, so a refusal never pays to enumerate
    an unbounded selection: the grouped partitions are limited to one more than the
    series ceiling, and the eligible observations to one more than theirs. Quality is
    deliberately not applied, because a series the caller filtered out still occupies the
    selection's series budget. ``retained_point_bound`` sums each series' own plottable
    count capped at the point budget, which is the exact ceiling extraction can reach; it
    is ``None`` once the series ceiling itself is exceeded, where the partial sum over the
    limited groups would mean nothing.
    """
    if observation_ceiling < 1 or series_ceiling < 1 or point_budget < 1:
        raise ValueError("Discovery ceilings and the point budget must be positive")
    unit_fingerprints = unit_evidence_fingerprints(db)
    domain = measurement_series_statement(
        _domain_filters(
            db,
            actor,
            run_ids=run_ids,
            metric_codes=metric_codes,
            start_hours=start_hours,
            end_hours=end_hours,
            phase_type=phase_type,
            acquisition_ids=acquisition_ids,
        ),
        unit_fingerprints=unit_fingerprints,
    ).subquery("discovery_domain")
    plottable = and_(
        domain.c.ineligibility_reason.is_(None),
        domain.c.variable_name.isnot(None),
        domain.c.time_hours.isnot(None),
        ~missing_reading_sql(domain.c.value_numeric),
    )
    partitions = (
        select(
            *_series_columns(domain),
            func.count().filter(plottable).label("plottable_count"),
        )
        .where(domain.c.acquisition_id.isnot(None), domain.c.measurement_type_id.isnot(None))
        .group_by(*_series_columns(domain))
        .limit(series_ceiling + 1)
        .subquery("discovered_series")
    )
    discovered, retained_bound = db.execute(
        select(
            func.count(),
            func.coalesce(
                func.sum(func.least(partitions.c.plottable_count, point_budget)), 0
            ),
        ).select_from(partitions)
    ).one()
    capped = (
        select(literal(1))
        .select_from(domain)
        .where(plottable)
        .limit(observation_ceiling + 1)
        .subquery("capped_eligible_observations")
    )
    return DiscoveredSeriesCounts(
        discovered_series=discovered,
        eligible_observations=db.execute(
            select(func.count()).select_from(capped)
        ).scalar_one(),
        observation_ceiling=observation_ceiling,
        series_ceiling=series_ceiling,
        retained_point_bound=None if discovered > series_ceiling else int(retained_bound),
    )
