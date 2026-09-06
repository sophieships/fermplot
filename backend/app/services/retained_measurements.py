"""Bounded PostgreSQL selection for plot-ready measurement series."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Sequence
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    Float,
    Integer,
    Text,
    and_,
    case,
    cast,
    false,
    func,
    literal,
    literal_column,
    null,
    or_,
    select,
    union,
    union_all,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID as PostgresUUID, aggregate_order_by
from sqlalchemy.orm import Session

from app.core.auth import workspace_enforcement_enabled
from app.core.authorization import active_workspace
from app.core.measurement_identity import metric_code_expression, metric_filter
from app.models.domain import Measurement, MeasurementType, ProcessPhase
from app.schemas.auth import Principal

GAP_FACTOR = 4


@dataclass(frozen=True)
class RetainedMeasurementRow:
    """One retained measurement's published columns and series facts; no ORM entity is built."""

    measurement_id: UUID
    run_id: str
    variable_name: str
    variable_display_name: str
    unit: str | None
    time_hours: float
    ts_utc: datetime | None
    value_numeric: float
    quality: str | None
    original_point_count: int
    median_interval_hours: float | None = None
    gap_after: bool = False


@dataclass(frozen=True)
class RetainedSeriesMetadata:
    """Bounded aggregate metadata for one run/public-variable pair."""

    run_id: str
    variable_name: str
    units: tuple[str, ...]
    methods: tuple[str, ...]
    bases: tuple[str, ...]
    legacy_identity_count: int
    missing_time_count: int
    non_numeric_count: int
    plottable_count: int


@dataclass(frozen=True)
class RetainedMeasurementResult:
    """Rows and aggregates transferred by the shared bounded query seam."""

    rows: tuple[RetainedMeasurementRow, ...]
    series_metadata: tuple[RetainedSeriesMetadata, ...]
    metadata_incomplete_counts: dict[str, int]
    quality_exclusions: tuple[dict, ...] = field(default_factory=tuple)

    @property
    def hydrated_measurement_count(self) -> int:
        """Report the exact number of measurement rows crossing into Python."""
        return len(self.rows)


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
    return select(literal(1)).where(
        ProcessPhase.run_id == Measurement.run_id,
        ProcessPhase.phase_type == phase_type,
        relative_match,
        absolute_match,
    ).exists()


def _domain_filters(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str | UUID],
    metric_codes: Sequence[str] | None,
    qualities: Sequence[str] | None,
    start_hours: float | None,
    end_hours: float | None,
    phase_type: str | None,
):
    filters = [Measurement.run_id.in_(run_ids)]
    if workspace_enforcement_enabled():
        filters.append(Measurement.workspace_id == active_workspace(actor).id)
    if qualities is not None:
        filters.append(Measurement.quality.in_(qualities))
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


def _display_name_expression(variable_name):
    """Public display name per `measurement_metric_identity`; `nullif` mirrors `"" or next`."""
    return func.coalesce(
        func.nullif(Measurement.measurement_metadata["variable_display_name"].astext, ""),
        func.nullif(MeasurementType.name, ""),
        variable_name,
    )


def _unit_expression():
    """Unit symbol, read from measurement metadata exactly as the ORM path does."""
    return Measurement.measurement_metadata["unit_symbol"].astext


def _filtered_statement(filters):
    """Project the filtered domain once for both the aggregates and the retained-row windows.

    Kept narrow on purpose: every extra column here grows the CTE tuplestore and
    the window sorts fed from it; ts_utc, quality, name and unit are re-read from
    the retained rows afterwards.
    """
    variable_name = metric_code_expression()
    return (
        select(
            Measurement.id.label("measurement_id"),
            Measurement.run_id.label("run_id"),
            variable_name.label("variable_name"),
            _unit_expression().label("unit"),
            MeasurementType.method.label("method"),
            MeasurementType.basis.label("basis"),
            MeasurementType.code.isnot(None).label("has_metric_code"),
            Measurement.time_hours.label("time_hours"),
            Measurement.value_numeric.label("value_numeric"),
        )
        .select_from(Measurement)
        .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
        .where(*filters)
    )


def _series_metadata_statement(filtered):
    """Bounded per-run/per-variable aggregates over the shared filtered relation."""
    usable_numeric = and_(
        filtered.c.value_numeric.isnot(None),
        filtered.c.value_numeric != cast(literal("NaN"), Float),
    )
    plottable = and_(
        filtered.c.variable_name.isnot(None),
        filtered.c.time_hours.isnot(None),
        usable_numeric,
    )
    return select(
        filtered.c.run_id.label("run_id"),
        filtered.c.variable_name.label("variable_name"),
        func.array_agg(func.distinct(filtered.c.unit))
        .filter(plottable, filtered.c.unit.isnot(None))
        .label("units"),
        func.array_agg(func.distinct(filtered.c.method))
        .filter(plottable, filtered.c.method.isnot(None))
        .label("methods"),
        func.array_agg(func.distinct(filtered.c.basis))
        .filter(plottable, filtered.c.basis.isnot(None))
        .label("bases"),
        func.count()
        .filter(filtered.c.variable_name.is_(None))
        .label("metadata_incomplete_count"),
        func.count()
        .filter(filtered.c.variable_name.isnot(None), filtered.c.has_metric_code.is_(False))
        .label("legacy_identity_count"),
        func.count()
        .filter(filtered.c.variable_name.isnot(None), filtered.c.time_hours.is_(None))
        .label("missing_time_count"),
        func.count()
        .filter(
            filtered.c.variable_name.isnot(None),
            filtered.c.time_hours.isnot(None),
            or_(filtered.c.value_numeric.is_(None), ~usable_numeric),
        )
        .label("non_numeric_count"),
        func.count().filter(plottable).label("plottable_count"),
    ).group_by(filtered.c.run_id, filtered.c.variable_name)


BASE_POINT_COLUMNS = (
    "measurement_id",
    "run_id",
    "variable_name",
    "unit",
    "time_hours",
    "original_point_count",
)
CADENCE_POINT_COLUMNS = ("median_interval_hours", "preceding_gap_count")


def _cadenced_cte(ordered):
    """Annotate every stored point with its series median interval and gap history."""
    interval_hours = (ordered.c.time_hours - ordered.c.previous_time_hours).label(
        "interval_hours"
    )
    intervals = select(ordered, interval_hours).cte("plot_measurement_intervals")
    positive_intervals = (
        select(
            intervals.c.run_id,
            intervals.c.variable_name,
            intervals.c.unit,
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
            positive_intervals.c.run_id,
            positive_intervals.c.variable_name,
            positive_intervals.c.unit,
            cast(
                func.percentile_cont(0.5).within_group(
                    positive_intervals.c.interval_hours
                ),
                Float,
            ).label("median_interval_hours"),
        )
        .group_by(
            positive_intervals.c.run_id,
            positive_intervals.c.variable_name,
            positive_intervals.c.unit,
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
                intervals.c.interval_hours
                > GAP_FACTOR * cadence.c.median_interval_hours,
                1,
            ),
            else_=0,
        )
    ).over(
        partition_by=(intervals.c.run_id, intervals.c.variable_name, intervals.c.unit),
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
            and_(
                cadence.c.run_id == intervals.c.run_id,
                cadence.c.variable_name == intervals.c.variable_name,
                cadence.c.unit.is_not_distinct_from(intervals.c.unit),
            ),
        )
        .cte("cadenced_plot_measurements")
    )


def _gap_flagged_cte(decimated):
    """Flag each retained point that a stored gap separates from the next retained one."""
    next_gap_count = func.lead(decimated.c.preceding_gap_count).over(
        partition_by=(decimated.c.run_id, decimated.c.variable_name, decimated.c.unit),
        order_by=(decimated.c.time_hours, decimated.c.measurement_id),
    )
    return select(
        *(decimated.c[name] for name in BASE_POINT_COLUMNS),
        decimated.c.median_interval_hours,
        # The last retained point has no successor, so lead() is null and no gap
        # is claimed past the end of the series.
        func.coalesce(
            next_gap_count > decimated.c.preceding_gap_count, false()
        ).label("gap_after"),
    ).cte("retained_plot_measurements")


def retained_cte(filtered, max_points: int, *, with_cadence: bool = True):
    """Select the exact retained measurement IDs from the shared filtered relation.

    `with_cadence` adds `median_interval_hours` and `gap_after` to the retained
    rows. The run-summary sparkline publishes neither and reads a page of runs in
    one statement, so it opts out rather than pay for the median.
    """
    plottable = (
        select(
            filtered.c.measurement_id,
            filtered.c.run_id,
            filtered.c.variable_name,
            filtered.c.unit,
            filtered.c.time_hours,
            filtered.c.value_numeric,
        )
        .where(
            filtered.c.variable_name.isnot(None),
            filtered.c.time_hours.isnot(None),
            filtered.c.value_numeric.isnot(None),
            filtered.c.value_numeric != cast(literal("NaN"), Float),
        )
        .cte("plot_measurements")
    )
    series_partition = (plottable.c.run_id, plottable.c.variable_name, plottable.c.unit)
    source_order = (plottable.c.time_hours, plottable.c.measurement_id)
    ordered = select(
        plottable,
        func.row_number()
        .over(partition_by=series_partition, order_by=source_order)
        .label("source_rank"),
        func.count().over(partition_by=series_partition).label("original_point_count"),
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
            (
                (points.c.source_rank - 1) * bucket_count
                + interior_count
                - 1
            )
            // interior_count
            - 1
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
            bucketed.c.run_id,
            bucketed.c.variable_name,
            bucketed.c.unit,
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


METADATA_RESULT_KIND = 0
ROW_RESULT_KIND = 1


def _run_data_statement(filters, max_points: int):
    """One statement returning the retained rows and, as one JSON row, the series aggregates.

    Both halves read the same `filtered_measurements` CTE; PostgreSQL
    materializes a CTE referenced twice, so the filtered set is scanned once.
    """
    filtered = _filtered_statement(filters).cte("filtered_measurements")
    metadata = _series_metadata_statement(filtered).cte("series_metadata")
    retained = retained_cte(filtered, max_points)

    metadata_payload = cast(
        select(
            func.json_agg(
                aggregate_order_by(
                    literal_column("series_metadata"),
                    metadata.c.run_id,
                    metadata.c.variable_name,
                )
            )
        )
        .select_from(metadata)
        .scalar_subquery(),
        Text,
    )

    metadata_branch = select(
        literal(METADATA_RESULT_KIND, Integer).label("result_kind"),
        cast(null(), PostgresUUID(as_uuid=True)).label("measurement_id"),
        cast(null(), PostgresUUID(as_uuid=True)).label("run_id"),
        cast(null(), Text).label("variable_name"),
        cast(null(), Text).label("variable_display_name"),
        cast(null(), Text).label("unit"),
        cast(null(), Float).label("time_hours"),
        cast(null(), TIMESTAMP(timezone=True)).label("ts_utc"),
        cast(null(), Float).label("value_numeric"),
        cast(null(), Text).label("quality"),
        cast(null(), BigInteger).label("original_point_count"),
        cast(null(), Float).label("median_interval_hours"),
        cast(null(), Boolean).label("gap_after"),
        metadata_payload.label("series_metadata"),
    )

    row_branch = (
        select(
            literal(ROW_RESULT_KIND, Integer),
            retained.c.measurement_id,
            retained.c.run_id,
            retained.c.variable_name,
            _display_name_expression(retained.c.variable_name),
            _unit_expression(),
            retained.c.time_hours,
            Measurement.ts_utc,
            Measurement.value_numeric,
            Measurement.quality,
            retained.c.original_point_count,
            retained.c.median_interval_hours,
            retained.c.gap_after,
            cast(null(), Text),
        )
        .select_from(Measurement)
        .join(retained, retained.c.measurement_id == Measurement.id)
        .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
    )

    combined = union_all(metadata_branch, row_branch).subquery("run_data_rows")
    # The aggregate row has no run_id; NULLS LAST puts it after every retained row.
    return select(combined).order_by(
        combined.c.run_id.nullslast(),
        combined.c.variable_name,
        combined.c.time_hours,
        combined.c.measurement_id,
    )


def select_retained_measurements(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str | UUID],
    max_points: int,
    metric_codes: Sequence[str] | None = None,
    qualities: Sequence[str] | None = None,
    start_hours: float | None = None,
    end_hours: float | None = None,
    phase_type: str | None = None,
) -> RetainedMeasurementResult:
    """Select exact extrema IDs in PostgreSQL, then transfer only retained columns."""
    if max_points < 2:
        raise ValueError("max_points must be at least 2")

    filters = _domain_filters(
        db,
        actor,
        run_ids=run_ids,
        metric_codes=metric_codes,
        qualities=qualities,
        start_hours=start_hours,
        end_hours=end_hours,
        phase_type=phase_type,
    )
    unfiltered = _domain_filters(
        db, actor, run_ids=run_ids, metric_codes=metric_codes, qualities=None,
        start_hours=start_hours, end_hours=end_hours, phase_type=phase_type,
    )
    excluded = []
    if qualities is not None:
        variable = metric_code_expression()
        unit = _unit_expression()
        statement = (
            select(
                Measurement.run_id, variable.label("variable_name"), unit.label("unit"),
                Measurement.quality, func.count().label("count"),
            )
            .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
            .where(*unfiltered, Measurement.quality.not_in(qualities), variable.isnot(None))
            .group_by(Measurement.run_id, variable, unit, Measurement.quality)
            .order_by(Measurement.run_id, variable, unit, Measurement.quality)
        )
        excluded = [
            {
                "run_id": str(row.run_id), "variable_name": row.variable_name,
                "unit": row.unit, "quality": row.quality, "count": row.count,
            }
            for row in db.execute(statement)
        ]
    rows: list[RetainedMeasurementRow] = []
    series_metadata: list[RetainedSeriesMetadata] = []
    metadata_incomplete_counts: dict[str, int] = {}
    for row in db.execute(_run_data_statement(filters, max_points)):
        if row.result_kind == ROW_RESULT_KIND:
            rows.append(
                RetainedMeasurementRow(
                    measurement_id=row.measurement_id,
                    run_id=str(row.run_id),
                    variable_name=row.variable_name,
                    variable_display_name=row.variable_display_name,
                    unit=row.unit,
                    time_hours=row.time_hours,
                    ts_utc=row.ts_utc,
                    value_numeric=row.value_numeric,
                    quality=row.quality,
                    original_point_count=int(row.original_point_count),
                    median_interval_hours=row.median_interval_hours,
                    gap_after=bool(row.gap_after),
                )
            )
            continue
        for series in json.loads(row.series_metadata or "[]"):
            run_id = str(series["run_id"])
            if series["variable_name"] is None:
                metadata_incomplete_counts[run_id] = int(series["metadata_incomplete_count"])
                continue
            series_metadata.append(
                RetainedSeriesMetadata(
                    run_id=run_id,
                    variable_name=series["variable_name"],
                    units=tuple(sorted(series["units"] or ())),
                    methods=tuple(sorted(series["methods"] or ())),
                    bases=tuple(sorted(series["bases"] or ())),
                    legacy_identity_count=int(series["legacy_identity_count"]),
                    missing_time_count=int(series["missing_time_count"]),
                    non_numeric_count=int(series["non_numeric_count"]),
                    plottable_count=int(series["plottable_count"]),
                )
            )

    return RetainedMeasurementResult(
        rows=tuple(rows),
        series_metadata=tuple(series_metadata),
        metadata_incomplete_counts=metadata_incomplete_counts,
        quality_exclusions=tuple(excluded),
    )
