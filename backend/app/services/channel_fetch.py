"""Stored channel rows of selected runs, decoded from binary arrays with overrides applied."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import NamedTuple
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import LargeBinary, Select, SmallInteger, case, cast, func, literal, select
from sqlalchemy.orm import Session, load_only
from sqlalchemy.sql.selectable import Exists

from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    Acquisition,
    AcquisitionSourceSegment,
    CurationAction,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementPointOverride,
    MeasurementType,
    Run,
    Unit,
)
from app.services.channel_binary_arrays import (
    CHANNEL_ARRAY_DTYPES,
    fetch_channel_arrays,
)
from app.services.stored_channel_eligibility import (
    ChannelIneligibility,
    stored_channel_ineligibility,
)

NO_INSTANT = np.iinfo(np.int64).min
EPOCH = datetime(2000, 1, 1, tzinfo=timezone.utc)
MICROSECOND = timedelta(microseconds=1)
_MICROSECONDS_PER_HOUR = 3_600_000_000
CHANNEL_UNIT_SYMBOL = func.coalesce(Unit.symbol, MeasurementChannel.unit_symbol)
_CONSTANTS = (
    MeasurementChannel.id,
    MeasurementChannel.run_id,
    MeasurementChannel.data_source_id,
    MeasurementChannel.ingestion_job_id,
    MeasurementChannel.acquisition_id,
    MeasurementChannel.acquisition_source_segment_id,
    MeasurementChannel.column_name,
    MeasurementChannel.time_source,
    MeasurementChannel.measurement_type_id,
    MeasurementChannel.measurement_type_version,
    MeasurementChannel.variable_display_name,
    MeasurementChannel.unit_symbol,
    MeasurementChannel.unit_id,
    MeasurementChannel.source_unit_id,
    MeasurementChannel.unit_resolution,
    MeasurementChannel.unit_evidence,
    MeasurementChannel.unit_review,
    MeasurementChannel.metric_mapping_id,
)


@dataclass(frozen=True, eq=False)
class StoredChannel:
    """One channel row and its points as ingestion stored them, after point overrides.

    Attributes:
        channel: The row's constants; its point arrays are not loaded.
        acquisition: Observation stream the channel belongs to.
        metric_code: Code of the channel's metric.
        metric_code_rank: Place of the code among the fetched codes in database order.
        metric_name: Display name of the metric.
        method: Method of the metric.
        basis: Reporting basis of the metric.
        unit: Symbol of the canonical unit, or the symbol the source gave.
        time_hours: Elapsed hours of every point.
        value: Value of every point, NaN where there is no number.
        stored_value: Value of every point as ingestion stored it, before point overrides.
        source_value: Value of every point in the source unit, NaN where the cell held no
            number; None where the row stores none or it was not requested.
        row_index: Source row of every point.
        instants: Microseconds since 2000-01-01 UTC, ``NO_INSTANT`` where there is none.
        quality: Index of every point's quality in ``CHANNEL_QUALITY_CODES``.
        quality_action_ids: Latest applied quality action by source row, if requested.
        unavailable: Which points the source reported without a finite value.
    """

    channel: MeasurementChannel
    acquisition: Acquisition
    metric_code: str
    metric_code_rank: int
    metric_name: str | None
    method: str | None
    basis: str | None
    unit: str | None
    time_hours: NDArray[np.float64]
    value: NDArray[np.float64]
    stored_value: NDArray[np.float64]
    source_value: NDArray[np.float64] | None
    row_index: NDArray[np.int64]
    instants: NDArray[np.int64]
    quality: NDArray[np.int16]
    quality_action_ids: dict[int, UUID]
    unavailable: NDArray[np.bool_]
    import_gap: bool
    source_row: str | None = None


class _PointOverride(NamedTuple):
    row_index: int
    quality: str | None
    value: float | None
    action_id: UUID


@dataclass(frozen=True)
class ChannelStats:
    """One stored chunk and the conditions for using its numeric aggregates."""

    channel: MeasurementChannel
    unit: str | None
    eligibility: ChannelIneligibility
    complete: bool
    last_ties: int
    import_gap: bool


def _import_gap() -> Exists:
    return (
        select(IngestionJob.id)
        .join(DataSource, DataSource.id == IngestionJob.data_source_id)
        .correlate(MeasurementChannel, MeasurementType)
        .where(
            DataSource.run_id == MeasurementChannel.run_id,
            IngestionJob.status == "completed",
            IngestionJob.step_details["parse"]["omitted_channels"].bool_op("?")(
                MeasurementChannel.column_name
            )
            | IngestionJob.step_details["parse"]["omitted_metrics"].bool_op("?")(
                MeasurementType.code
            ),
        )
        .exists()
    )


def applied_point_override(*, quality_only: bool = False) -> Exists:
    override = MeasurementPointOverride
    statement = (
        select(literal(1))
        .select_from(override)
        .join(CurationAction, CurationAction.id == override.curation_action_id)
        .where(
            override.workspace_id == MeasurementChannel.workspace_id,
            override.data_source_id == MeasurementChannel.data_source_id,
            override.column_name == MeasurementChannel.column_name,
            CurationAction.status == "applied",
        )
    )
    if quality_only:
        statement = statement.where(override.quality.is_not(None))
    return statement.exists()


def channel_stats(
    db: Session,
    workspace_id: UUID,
    run_ids: Sequence[UUID],
    codes: Sequence[str],
    last_codes: Sequence[str],
    fingerprints: dict[str, str],
    *,
    trace_codes: Sequence[str] = (),
) -> tuple[dict[str, str], dict[tuple[str, str], list[ChannelStats]]]:
    """Read names and chunk statistics, counting final ties before the source row tiebreak."""
    row = MeasurementChannel
    bad = cast(literal(CHANNEL_QUALITY_CODES.index("bad")), SmallInteger)
    complete = (
        row.value_condition.is_(None)
        & row.last_value.is_not(None)
        & row.min_value.is_not(None)
        & row.max_value.is_not(None)
        & func.array_position(row.quality, bad).is_(None)
        & ~applied_point_override()
    )
    if trace_codes:
        # The interpolation reader rejects a repeated time anywhere on a trace,
        # even when the requested endpoint itself is unique.
        hour = func.unnest(row.time_hours).column_valued("hour")
        distinct_hours = select(func.count(hour.distinct())).correlate(row).scalar_subquery()
        complete &= case(
            (MeasurementType.code.in_(trace_codes), distinct_hours == row.point_count),
            else_=True,
        )
    ties = case(
        (
            MeasurementType.code.in_(last_codes),
            func.cardinality(func.array_positions(row.time_hours, row.last_time_hours)),
        ),
        else_=0,
    )
    rows = db.execute(
        select(
            MeasurementType.code,
            MeasurementType.name,
            row,
            CHANNEL_UNIT_SYMBOL,
            complete,
            ties,
            _import_gap(),
        )
        .select_from(MeasurementType)
        .outerjoin(
            row,
            (row.measurement_type_id == MeasurementType.id)
            & (row.workspace_id == workspace_id)
            & row.run_id.in_(run_ids),
        )
        .outerjoin(Unit, Unit.id == row.unit_id)
        .where(MeasurementType.code.in_([code for code in codes if "\x00" not in code]))
        .options(
            load_only(
                row.run_id,
                row.acquisition_id,
                row.measurement_type_id,
                row.measurement_type_version,
                row.unit_id,
                row.source_unit_id,
                row.unit_resolution,
                row.unit_evidence,
                row.unit_review,
                row.point_count,
                row.last_time_hours,
                row.min_value,
                row.max_value,
                row.last_value,
                raiseload=True,
            )
        )
    )
    names = {}
    groups: dict[tuple[str, str], list[ChannelStats]] = {}
    for code, name, channel, unit, whole, count, gap in rows:
        names[code] = name
        if channel is not None:
            eligibility = stored_channel_ineligibility(channel, unit_fingerprints=fingerprints)
            groups.setdefault((str(channel.run_id), code), []).append(
                ChannelStats(channel, unit, eligibility, whole, count, gap)
            )
    return names, groups


def channel_overrides(
    db: Session, workspace_id: UUID, columns: set[tuple[UUID, str]]
) -> dict[tuple[UUID, str], list[_PointOverride]]:
    by_column: dict[tuple[UUID, str], list[_PointOverride]] = {}
    if not columns:
        return by_column
    for source_id, column_name, row_index, quality, value, action_id in db.execute(
        select(
            MeasurementPointOverride.data_source_id,
            MeasurementPointOverride.column_name,
            MeasurementPointOverride.row_index,
            MeasurementPointOverride.quality,
            MeasurementPointOverride.value,
            MeasurementPointOverride.curation_action_id,
        )
        .join(CurationAction, CurationAction.id == MeasurementPointOverride.curation_action_id)
        .where(
            MeasurementPointOverride.workspace_id == workspace_id,
            MeasurementPointOverride.data_source_id.in_(sorted({source for source, _ in columns})),
            MeasurementPointOverride.column_name.in_(sorted({name for _, name in columns})),
            CurationAction.status == "applied",
        )
        .order_by(CurationAction.created_at, CurationAction.id)
    ):
        if (source_id, column_name) in columns:
            by_column.setdefault((source_id, column_name), []).append(
                _PointOverride(row_index, quality, value, action_id)
            )
    return by_column


def _apply_overrides(
    overrides: list[_PointOverride],
    row_index: NDArray[np.int64],
    quality: NDArray[np.int16],
    values: NDArray[np.float64],
) -> None:
    """Lay the overrides over one chunk in action order, so the latest one wins a field."""
    if not overrides or not row_index.size:
        return
    order = np.argsort(row_index, kind="stable")
    ordered_rows = row_index[order]
    rows = np.fromiter(
        (entry.row_index for entry in overrides), dtype=np.int64, count=len(overrides)
    )
    slots = np.minimum(np.searchsorted(ordered_rows, rows), ordered_rows.size - 1)
    held = ordered_rows[slots] == rows
    for entry, slot in zip(
        (override for override, here in zip(overrides, held, strict=True) if here),
        slots[held],
        strict=True,
    ):
        position = order[slot]
        if entry.quality is not None:
            quality[position] = CHANNEL_QUALITY_CODES.index(entry.quality)
        if entry.value is not None:
            values[position] = entry.value


def _projected_instants(times: NDArray[np.float64], origin: datetime) -> NDArray[np.int64]:
    """Place elapsed hours on the run origin exactly as ``project_instant`` does."""
    return (origin - EPOCH) // MICROSECOND + np.rint(times * _MICROSECONDS_PER_HOUR).astype(
        np.int64
    )


def stored_channel_metadata_statement(
    workspace_id: UUID,
    *,
    run_ids: Sequence[str | UUID],
    metric_codes: Sequence[str] | None = None,
    acquisition_ids: Sequence[UUID] | None = None,
    channel_ids: Sequence[UUID] | None = None,
    start_hours: float | None = None,
    end_hours: float | None = None,
) -> Select[
    MeasurementChannel,
    Acquisition,
    datetime | None,
    str,
    int,
    str,
    str | None,
    str | None,
    str,
    bool,
]:
    """Select channel metadata, acquisition, metric, and run origin without point arrays."""
    filters = [
        MeasurementChannel.run_id.in_(run_ids),
        MeasurementChannel.workspace_id == workspace_id,
    ]
    if acquisition_ids is not None:
        filters.append(MeasurementChannel.acquisition_id.in_(acquisition_ids))
    if channel_ids is not None:
        filters.append(MeasurementChannel.id.in_(channel_ids))
    if metric_codes is not None:
        filters.append(
            MeasurementType.code.in_([code for code in metric_codes if "\x00" not in code])
        )
    if start_hours is not None:
        filters.append(MeasurementChannel.last_time_hours >= start_hours)
    if end_hours is not None:
        filters.append(MeasurementChannel.first_time_hours <= end_hours)
    return (
        select(
            MeasurementChannel,
            Acquisition,
            Run.origin_ts_utc,
            MeasurementType.code,
            func.dense_rank().over(order_by=MeasurementType.code),
            MeasurementType.name,
            MeasurementType.method,
            MeasurementType.basis,
            CHANNEL_UNIT_SYMBOL,
            _import_gap(),
        )
        .join(MeasurementType, MeasurementType.id == MeasurementChannel.measurement_type_id)
        .join(Acquisition, Acquisition.id == MeasurementChannel.acquisition_id)
        .join(Run, Run.id == MeasurementChannel.run_id)
        .outerjoin(Unit, Unit.id == MeasurementChannel.unit_id)
        .where(*filters)
        .options(load_only(*_CONSTANTS, raiseload=True))
        .order_by(
            MeasurementChannel.ingestion_job_id,
            MeasurementChannel.acquisition_source_segment_id,
            MeasurementChannel.chunk_no,
        )
    )


def stored_channel_statement(
    workspace_id: UUID,
    *,
    run_ids: Sequence[str | UUID],
    metric_codes: Sequence[str] | None = None,
    acquisition_ids: Sequence[UUID] | None = None,
    channel_ids: Sequence[UUID] | None = None,
    start_hours: float | None = None,
    end_hours: float | None = None,
    include_source_value: bool = True,
) -> Select[
    MeasurementChannel,
    Acquisition,
    datetime | None,
    str,
    int,
    str,
    str | None,
    str | None,
    str,
    bool,
    bytes,
    *tuple[object, ...],
]:
    """Build the statement that selects channel rows and their binary point arrays."""
    return stored_channel_metadata_statement(
        workspace_id,
        run_ids=run_ids,
        metric_codes=metric_codes,
        acquisition_ids=acquisition_ids,
        channel_ids=channel_ids,
        start_hours=start_hours,
        end_hours=end_hours,
    ).add_columns(
        *(
            func.array_send(getattr(MeasurementChannel, name), type_=LargeBinary())
            for name in CHANNEL_ARRAY_DTYPES
            if include_source_value or name != "source_value"
        )
    )


def fetch_stored_channels(
    db: Session,
    workspace_id: UUID,
    *,
    run_ids: Sequence[str | UUID],
    metric_codes: Sequence[str] | None = None,
    acquisition_ids: Sequence[UUID] | None = None,
    channel_ids: Sequence[UUID] | None = None,
    start_hours: float | None = None,
    end_hours: float | None = None,
    include_quality_actions: bool = False,
    include_source_value: bool = True,
) -> list[StoredChannel]:
    """Fetch every channel row of the runs that can hold a point of the selection.

    Point arrays are read over PostgreSQL's binary protocol and decoded directly into NumPy
    without text hex-encoding or per-element Python boxing. A channel whose time is projected
    stores no instants, so each is the run origin plus the point's elapsed hours, as the
    curated row holds it (``docs/contracts/source-interpretation.md``). Each point's quality
    and value are the ones the latest applied curation action that set them left
    (``docs/contracts/measurement-rw.md``, "Point overrides"). The hour window only leaves
    out rows wholly outside it.

    Args:
        db: Session of the snapshot to read.
        workspace_id: Workspace that owns the runs.
        run_ids: Runs to read.
        metric_codes: Metric codes to keep; None keeps every metric.
        acquisition_ids: Acquisitions to keep; None keeps every acquisition.
        channel_ids: Channel rows to keep; None keeps every row.
        start_hours: Earliest elapsed hour the selection can hold.
        end_hours: Latest elapsed hour the selection can hold.
        include_quality_actions: Include the latest action that set each overridden quality.
        include_source_value: Include the ``source_value`` array when stored; pass ``False``
            for callers that only inspect canonical values.
    """
    rows = db.execute(
        stored_channel_metadata_statement(
            workspace_id,
            run_ids=run_ids,
            metric_codes=metric_codes,
            acquisition_ids=acquisition_ids,
            channel_ids=channel_ids,
            start_hours=start_hours,
            end_hours=end_hours,
        )
        .join(
            AcquisitionSourceSegment,
            AcquisitionSourceSegment.id == MeasurementChannel.acquisition_source_segment_id,
        )
        .add_columns(
            AcquisitionSourceSegment.segment_metadata["channel_descriptor"]["source_row"].astext
        )
    ).all()
    if not rows:
        return []
    arrays_by_id = fetch_channel_arrays(
        db,
        [row[0].id for row in rows],
        include_source_value=include_source_value,
        no_instant=NO_INSTANT,
    )
    overrides = channel_overrides(
        db, workspace_id, {(row[0].data_source_id, row[0].column_name) for row in rows}
    )
    stored = []
    for (
        channel,
        acquisition,
        origin,
        code,
        rank,
        name,
        method,
        basis,
        unit,
        gap,
        source_row,
    ) in rows:
        decoded = arrays_by_id.get(channel.id)
        if decoded is None:
            continue
        times = decoded.time_hours
        values = decoded.value
        row_index = decoded.row_index
        count = times.size
        if decoded.instants is not None:
            instants = decoded.instants
        elif channel.time_source == "projected" and origin is not None:
            instants = _projected_instants(times, origin)
        else:
            instants = np.full(count, NO_INSTANT, dtype=np.int64)
        quality = np.zeros(count, dtype=np.int16) if decoded.quality is None else decoded.quality
        unavailable = (
            np.zeros(count, dtype=np.bool_) if decoded.unavailable is None else decoded.unavailable
        )
        column_overrides = overrides.get((channel.data_source_id, channel.column_name), [])
        stored_values = values.copy() if column_overrides else values
        _apply_overrides(column_overrides, row_index, quality, values)
        stored.append(
            StoredChannel(
                channel=channel,
                source_row=source_row,
                acquisition=acquisition,
                metric_code=code,
                metric_code_rank=rank,
                metric_name=name,
                method=method,
                basis=basis,
                unit=unit,
                time_hours=times,
                value=values,
                stored_value=stored_values,
                source_value=decoded.source_value,
                row_index=row_index,
                instants=instants,
                quality=quality,
                quality_action_ids={
                    entry.row_index: entry.action_id
                    for entry in column_overrides
                    if entry.quality is not None
                }
                if include_quality_actions
                else {},
                unavailable=unavailable,
                import_gap=gap,
            )
        )
    return stored
