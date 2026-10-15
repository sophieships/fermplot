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

from app.core.authorization import active_workspace
from app.core.measurement_identity import metric_code_expression, metric_filter
from app.models.domain import (
    Acquisition,
    Measurement,
    MeasurementNormalized,
    MeasurementType,
    ProcessPhase,
    Unit,
    ValueCondition,
)
from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView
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


@dataclass(frozen=True)
class RetainedSeriesIdentity:
    """One native series; catalogue and view identity are supplied by its read snapshot."""

    run_id: str
    variable_name: str
    acquisition: AcquisitionRead | None
    measurement_type_id: UUID | None
    measurement_type_version: int | None
    unit_id: UUID | None
    unit: str | None
    method: str | None
    basis: str | None
    ineligibility_reason: str | None

    @property
    def key(self) -> tuple:
        """Return the same scientific partition used by PostgreSQL."""
        return (
            self.run_id,
            self.acquisition.id if self.acquisition else None,
            self.measurement_type_id,
            self.measurement_type_version,
            self.unit_id,
            self.unit,
        )

    def descriptor(self, catalog_fingerprint: str, view: SeriesView) -> SeriesDescriptor:
        """Freeze a known native series in the requested coordinate view."""
        if self.acquisition is None or self.measurement_type_id is None:
            raise ValueError("An unresolved observation cannot identify a scientific series")
        return SeriesDescriptor(
            acquisition=self.acquisition,
            metric_id=self.measurement_type_id,
            metric_version=self.measurement_type_version,
            unit_id=self.unit_id,
            unit_symbol=self.unit,
            method=self.method,
            basis=self.basis,
            catalog_fingerprint=catalog_fingerprint,
            view=view,
        )


@dataclass(frozen=True)
class RetainedMeasurementRow(RetainedSeriesIdentity):
    """One retained stored observation and the facts of its complete native series."""

    measurement_id: UUID
    variable_display_name: str
    time_hours: float
    ts_utc: datetime | None
    value_numeric: float
    quality: str | None
    observation_origin: dict
    original_point_count: int
    missing_absolute_count: int
    median_interval_hours: float | None = None
    gap_after: bool = False
    gap_reason: str | None = None
    terminal_gap_reason: str | None = None


@dataclass(frozen=True)
class RetainedSeriesMetadata(RetainedSeriesIdentity):
    """Bounded aggregate metadata for one complete native series."""

    legacy_identity_count: int
    missing_time_count: int
    non_numeric_count: int
    plottable_count: int
    missing_absolute_count: int


@dataclass(frozen=True)
class RetainedMeasurementResult:
    """Rows and aggregates transferred by the shared bounded query seam."""

    rows: tuple[RetainedMeasurementRow, ...]
    series_metadata: tuple[RetainedSeriesMetadata, ...]
    metadata_incomplete_counts: dict[str, int]
    quality_exclusions: tuple[dict, ...] = field(default_factory=tuple)
    eligibility_exclusions: tuple[dict, ...] = field(default_factory=tuple)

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
    qualities: Sequence[str] | None,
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
    return func.coalesce(Unit.symbol, Measurement.measurement_metadata["unit_symbol"].astext)


def _acquisition_payload():
    return case(
        (
            Acquisition.id.isnot(None),
            func.jsonb_build_object(
                "id",
                Acquisition.id,
                "run_id",
                Acquisition.run_id,
                "source_kind",
                Acquisition.source_kind,
                "identity_status",
                Acquisition.identity_status,
                "native_origin",
                Acquisition.native_origin,
                "instrument_label",
                Acquisition.instrument_label,
                "channel_label",
                Acquisition.channel_label,
                "technical_replicate_label",
                Acquisition.technical_replicate_label,
            ),
        ),
        else_=null(),
    )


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
            func.coalesce(
                and_(
                    MeasurementNormalized.value_condition != ValueCondition.FINITE.value,
                    or_(
                        Measurement.value_numeric.is_(None),
                        Measurement.value_numeric == cast(literal("NaN"), Float),
                    ),
                ),
                false(),
            ).label("unavailable"),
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


def _series_metadata_statement(filtered):
    """Count each full native series without transferring its observations."""
    usable_numeric = and_(
        filtered.c.value_numeric.isnot(None),
        filtered.c.value_numeric != cast(literal("NaN"), Float),
    )
    plottable = and_(
        filtered.c.ineligibility_reason.is_(None),
        filtered.c.variable_name.isnot(None),
        filtered.c.time_hours.isnot(None),
        usable_numeric,
    )
    grouped = (
        select(
            *_series_columns(filtered),
            filtered.c.variable_name,
            filtered.c.method,
            filtered.c.basis,
            filtered.c.ineligibility_reason,
            func.count()
            .filter(filtered.c.variable_name.is_(None))
            .label("metadata_incomplete_count"),
            func.count()
            .filter(filtered.c.has_metric_code.is_(False))
            .label("legacy_identity_count"),
            func.count().filter(filtered.c.time_hours.is_(None)).label("missing_time_count"),
            func.count()
            .filter(filtered.c.time_hours.isnot(None), ~usable_numeric)
            .label("non_numeric_count"),
            func.count().filter(plottable).label("plottable_count"),
            func.count()
            .filter(plottable, filtered.c.ts_utc.is_(None))
            .label("missing_absolute_count"),
        )
        .group_by(
            *_series_columns(filtered),
            filtered.c.variable_name,
            filtered.c.method,
            filtered.c.basis,
            filtered.c.ineligibility_reason,
        )
        .subquery("native_series_metadata")
    )
    return select(grouped, _acquisition_payload().label("acquisition")).outerjoin(
        Acquisition,
        Acquisition.id == grouped.c.acquisition_id,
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
CADENCE_POINT_COLUMNS = ("median_interval_hours", "preceding_gap_count")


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


SEQUENCE_COLUMNS = (*SERIES_COLUMNS, "time_hours", *ORIGIN_COLUMNS, "measurement_id")


def _unavailable_counted_cte(decimated, filtered):
    """Count the unavailable observations stored before each retained point.

    Only the retained points and the unavailable observations are sorted together, so
    the count costs nothing on a series the source reported in full.
    """
    unavailable = select(
        *(filtered.c[name] for name in SEQUENCE_COLUMNS), literal(1).label("unavailable")
    ).where(
        filtered.c.unavailable,
        filtered.c.ineligibility_reason.is_(None),
        filtered.c.variable_name.isnot(None),
        filtered.c.time_hours.isnot(None),
    )
    retained = select(
        *(decimated.c[name] for name in SEQUENCE_COLUMNS), literal(0).label("unavailable")
    )
    sequence = union_all(retained, unavailable).subquery("plot_observation_sequence")
    partition = _series_columns(sequence)
    order = (
        sequence.c.time_hours,
        *(sequence.c[name] for name in ORIGIN_COLUMNS),
        sequence.c.measurement_id,
    )
    counted = select(
        sequence.c.measurement_id,
        sequence.c.unavailable,
        func.sum(sequence.c.unavailable)
        .over(partition_by=partition, order_by=order, rows=(None, 0))
        .label("preceding_unavailable_count"),
        func.sum(sequence.c.unavailable)
        .over(partition_by=partition)
        .label("unavailable_count"),
    ).subquery("counted_plot_observations")
    return (
        select(
            decimated,
            counted.c.preceding_unavailable_count,
            counted.c.unavailable_count,
        )
        .join(counted, counted.c.measurement_id == decimated.c.measurement_id)
        .where(counted.c.unavailable == 0)
        .cte("sequenced_plot_measurements")
    )


def _gap_flagged_cte(decimated, filtered):
    """Flag each retained point that a stored gap or unavailable value separates from the next."""
    sequenced = _unavailable_counted_cte(decimated, filtered)
    window = {
        "partition_by": _series_columns(sequenced),
        "order_by": (
            sequenced.c.time_hours,
            *(sequenced.c[name] for name in ORIGIN_COLUMNS),
            sequenced.c.measurement_id,
        ),
    }
    next_gap_count = func.lead(sequenced.c.preceding_gap_count).over(**window)
    next_unavailable_count = func.lead(sequenced.c.preceding_unavailable_count).over(**window)
    # The last retained point has no successor, so lead() is null and no gap
    # is claimed past the end of the series.
    cadence_break = func.coalesce(next_gap_count > sequenced.c.preceding_gap_count, false())
    unavailable_break = func.coalesce(
        next_unavailable_count > sequenced.c.preceding_unavailable_count, false()
    )
    return select(
        *(sequenced.c[name] for name in BASE_POINT_COLUMNS),
        sequenced.c.median_interval_hours,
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
                    sequenced.c.unavailable_count > sequenced.c.preceding_unavailable_count,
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
    plottable = (
        select(
            filtered.c.measurement_id,
            *_series_columns(filtered),
            *(filtered.c[name] for name in ORIGIN_COLUMNS),
            filtered.c.variable_name,
            filtered.c.time_hours,
            filtered.c.ts_utc,
            filtered.c.value_numeric,
        )
        .where(
            filtered.c.ineligibility_reason.is_(None),
            filtered.c.variable_name.isnot(None),
            filtered.c.time_hours.isnot(None),
            filtered.c.value_numeric.isnot(None),
            filtered.c.value_numeric != cast(literal("NaN"), Float),
        )
        .cte("plot_measurements")
    )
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
    return _gap_flagged_cte(decimated, filtered)


METADATA_RESULT_KIND = 0
ROW_RESULT_KIND = 1


def _run_data_statement(filters, max_points: int, *, unit_fingerprints: dict[str, str]):
    """Return retained observations and bounded metadata from one filtered scan."""
    filtered = measurement_series_statement(filters, unit_fingerprints=unit_fingerprints).cte(
        "filtered_measurements"
    )
    metadata = _series_metadata_statement(filtered).cte("series_metadata")
    retained = retained_cte(filtered, max_points)
    metadata_payload = cast(
        select(
            func.json_agg(
                aggregate_order_by(
                    literal_column("series_metadata"),
                    metadata.c.run_id,
                    metadata.c.variable_name,
                    metadata.c.acquisition_id,
                    metadata.c.measurement_type_version,
                    metadata.c.unit_id,
                    metadata.c.unit,
                )
            )
        )
        .select_from(metadata)
        .scalar_subquery(),
        Text,
    )
    result_types = (
        ("measurement_id", PostgresUUID(as_uuid=True)),
        ("run_id", PostgresUUID(as_uuid=True)),
        ("variable_name", Text),
        ("variable_display_name", Text),
        ("unit", Text),
        ("time_hours", Float),
        ("ts_utc", TIMESTAMP(timezone=True)),
        ("value_numeric", Float),
        ("quality", Text),
        ("original_point_count", BigInteger),
        ("median_interval_hours", Float),
        ("gap_after", Boolean),
        ("gap_reason", Text),
        ("terminal_gap_reason", Text),
        ("acquisition", Text),
        ("acquisition_id", PostgresUUID(as_uuid=True)),
        ("measurement_type_id", PostgresUUID(as_uuid=True)),
        ("measurement_type_version", Integer),
        ("unit_id", PostgresUUID(as_uuid=True)),
        ("method", Text),
        ("basis", Text),
        ("observation_origin", Text),
        ("missing_absolute_count", BigInteger),
        ("origin_source", Text),
        ("origin_row", Integer),
        ("origin_column", Text),
        ("origin_metric", Text),
    )
    metadata_branch = select(
        literal(METADATA_RESULT_KIND, Integer).label("result_kind"),
        *(cast(null(), data_type).label(name) for name, data_type in result_types),
        metadata_payload.label("series_metadata"),
    )
    row_branch = (
        select(
            literal(ROW_RESULT_KIND, Integer),
            retained.c.measurement_id,
            retained.c.run_id,
            retained.c.variable_name,
            _display_name_expression(retained.c.variable_name),
            retained.c.unit,
            retained.c.time_hours,
            Measurement.ts_utc,
            Measurement.value_numeric,
            Measurement.quality,
            retained.c.original_point_count,
            retained.c.median_interval_hours,
            retained.c.gap_after,
            retained.c.gap_reason,
            retained.c.terminal_gap_reason,
            cast(_acquisition_payload(), Text),
            retained.c.acquisition_id,
            retained.c.measurement_type_id,
            retained.c.measurement_type_version,
            retained.c.unit_id,
            MeasurementType.method,
            MeasurementType.basis,
            cast(Measurement.observation_origin, Text),
            retained.c.missing_absolute_count,
            *(retained.c[name] for name in ORIGIN_COLUMNS),
            cast(null(), Text),
        )
        .select_from(Measurement)
        .join(retained, retained.c.measurement_id == Measurement.id)
        .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
        .join(Acquisition, Acquisition.id == retained.c.acquisition_id)
    )
    combined = union_all(metadata_branch, row_branch).subquery("run_data_rows")
    return select(combined).order_by(
        combined.c.run_id.nullslast(),
        combined.c.variable_name,
        combined.c.acquisition_id,
        combined.c.measurement_type_version,
        combined.c.unit_id,
        combined.c.unit,
        combined.c.time_hours,
        *(combined.c[name] for name in ORIGIN_COLUMNS),
        combined.c.measurement_id,
    )


def _read_series_identity(
    row: dict,
    acquisitions: dict[str, AcquisitionRead],
    *,
    ineligibility_reason: str | None = None,
) -> dict:
    acquisition = None
    if row["acquisition"] is not None:
        payload = (
            json.loads(row["acquisition"])
            if isinstance(row["acquisition"], str)
            else row["acquisition"]
        )
        acquisition_id = str(payload["id"])
        if acquisition_id not in acquisitions:
            acquisitions[acquisition_id] = AcquisitionRead.model_validate(payload)
        acquisition = acquisitions[acquisition_id]
    return {
        "run_id": str(row["run_id"]),
        "variable_name": row["variable_name"],
        "acquisition": acquisition,
        "measurement_type_id": UUID(str(row["measurement_type_id"]))
        if row["measurement_type_id"]
        else None,
        "measurement_type_version": row["measurement_type_version"],
        "unit_id": UUID(str(row["unit_id"])) if row["unit_id"] else None,
        "unit": row["unit"],
        "method": row["method"],
        "basis": row["basis"],
        "ineligibility_reason": ineligibility_reason,
    }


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
            qualities=None,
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
        domain.c.value_numeric.isnot(None),
        domain.c.value_numeric != cast(literal("NaN"), Float),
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
        eligible_observations=db.scalar(select(func.count()).select_from(capped)),
        observation_ceiling=observation_ceiling,
        series_ceiling=series_ceiling,
        retained_point_bound=None if discovered > series_ceiling else int(retained_bound),
    )


def select_retained_measurements(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str | UUID],
    max_points: int,
    metric_codes: Sequence[str] | None = None,
    acquisition_ids: Sequence[UUID] | None = None,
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
        acquisition_ids=acquisition_ids,
    )
    unfiltered = _domain_filters(
        db,
        actor,
        run_ids=run_ids,
        metric_codes=metric_codes,
        qualities=None,
        start_hours=start_hours,
        end_hours=end_hours,
        phase_type=phase_type,
        acquisition_ids=acquisition_ids,
    )
    excluded = []
    eligibility_exclusions = []
    unit_fingerprints = unit_evidence_fingerprints(db)
    domain = measurement_series_statement(unfiltered, unit_fingerprints=unit_fingerprints).cte(
        "unfiltered_plot_domain"
    )
    if qualities is not None:
        quality_counts = (
            select(
                *_series_columns(domain),
                domain.c.variable_name,
                domain.c.method,
                domain.c.basis,
                domain.c.quality,
                func.count().label("count"),
            )
            .where(
                domain.c.ineligibility_reason.is_(None),
                domain.c.quality.not_in(qualities),
                domain.c.variable_name.isnot(None),
            )
            .group_by(
                *_series_columns(domain),
                domain.c.variable_name,
                domain.c.method,
                domain.c.basis,
                domain.c.quality,
            )
            .subquery("quality_excluded_series")
        )
        statement = (
            select(quality_counts, _acquisition_payload().label("acquisition"))
            .join(
                Acquisition,
                Acquisition.id == quality_counts.c.acquisition_id,
            )
            .order_by(*_series_columns(quality_counts), quality_counts.c.quality)
        )
        excluded = [dict(row) for row in db.execute(statement).mappings()]
    reason_statement = (
        select(
            domain.c.run_id,
            domain.c.acquisition_id,
            domain.c.measurement_type_id,
            domain.c.variable_name,
            domain.c.unit_id,
            domain.c.unit,
            domain.c.ineligibility_reason,
            func.count().label("count"),
        )
        .where(domain.c.ineligibility_reason.isnot(None))
        .group_by(
            domain.c.run_id,
            domain.c.acquisition_id,
            domain.c.measurement_type_id,
            domain.c.variable_name,
            domain.c.unit_id,
            domain.c.unit,
            domain.c.ineligibility_reason,
        )
        .order_by(
            domain.c.run_id,
            domain.c.variable_name,
            domain.c.acquisition_id,
            domain.c.ineligibility_reason,
        )
    )
    eligibility_exclusions = [dict(row) for row in db.execute(reason_statement).mappings()]
    rows: list[RetainedMeasurementRow] = []
    series_metadata: list[RetainedSeriesMetadata] = []
    metadata_incomplete_counts: dict[str, int] = {}
    acquisitions: dict[str, AcquisitionRead] = {}
    for row in db.execute(
        _run_data_statement(filters, max_points, unit_fingerprints=unit_fingerprints)
    ).mappings():
        if row["result_kind"] == ROW_RESULT_KIND:
            rows.append(
                RetainedMeasurementRow(
                    **_read_series_identity(row, acquisitions),
                    measurement_id=row["measurement_id"],
                    variable_display_name=row["variable_display_name"],
                    time_hours=row["time_hours"],
                    ts_utc=row["ts_utc"],
                    value_numeric=row["value_numeric"],
                    quality=row["quality"],
                    observation_origin=json.loads(row["observation_origin"]),
                    original_point_count=int(row["original_point_count"]),
                    missing_absolute_count=int(row["missing_absolute_count"]),
                    median_interval_hours=row["median_interval_hours"],
                    gap_after=bool(row["gap_after"]),
                    gap_reason=row["gap_reason"],
                    terminal_gap_reason=row["terminal_gap_reason"],
                )
            )
            continue
        for series in json.loads(row["series_metadata"] or "[]"):
            run_id = str(series["run_id"])
            if series["variable_name"] is None:
                metadata_incomplete_counts[run_id] = metadata_incomplete_counts.get(
                    run_id, 0
                ) + int(series["metadata_incomplete_count"])
                continue
            series_metadata.append(
                RetainedSeriesMetadata(
                    **_read_series_identity(
                        series, acquisitions, ineligibility_reason=series["ineligibility_reason"]
                    ),
                    legacy_identity_count=int(series["legacy_identity_count"]),
                    missing_time_count=int(series["missing_time_count"]),
                    non_numeric_count=int(series["non_numeric_count"]),
                    plottable_count=int(series["plottable_count"]),
                    missing_absolute_count=int(series["missing_absolute_count"]),
                )
            )
    for exclusion in excluded:
        exclusion["identity"] = RetainedSeriesIdentity(
            **_read_series_identity(exclusion, acquisitions)
        )
    return RetainedMeasurementResult(
        rows=tuple(rows),
        series_metadata=tuple(series_metadata),
        metadata_incomplete_counts=metadata_incomplete_counts,
        quality_exclusions=tuple(excluded),
        eligibility_exclusions=tuple(eligibility_exclusions),
    )
