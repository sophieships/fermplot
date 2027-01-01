"""Run workbook readings and the labels and time frames shared with comparisons."""

from collections.abc import Iterator
from itertools import batched
from math import isfinite
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import CHANNEL_QUALITY_CODES, MeasurementChannel, Run
from app.schemas.series import SeriesDescriptor, SeriesView
from app.services.channel_fetch import (
    EPOCH,
    MICROSECOND,
    NO_INSTANT,
    StoredChannel,
    fetch_stored_channels,
)
from app.services.channel_series import point_reasons
from app.services.endpoint_readings import readings_by_sample
from app.services.excel import ExcelData, ExcelSeries, OnlineGrid
from app.services.run_export import assay_export_rows
from app.services.run_export_timeseries import _channel_series_metadata, _export_values
from app.services.scientific_eligibility import REPORTABLE_REASONS


def series_label(descriptor: SeriesDescriptor, *fields: str | None) -> str:
    acquisition = descriptor.acquisition
    return " · ".join(
        dict.fromkeys(
            v
            for v in (
                acquisition.instrument_label,
                acquisition.channel_label,
                acquisition.technical_replicate_label,
                descriptor.method,
                *fields,
            )
            if v is not None and v != ""
        )
    )


def series_frame(descriptor: SeriesDescriptor) -> str:
    view = descriptor.view
    origin = descriptor.acquisition.native_origin
    if view.frame == "absolute":
        return "Clock time"
    if view.frame == "anchor_relative":
        return f"Hours from {view.anchor_event_type}"
    if origin.kind == "source_relative" and view.run_origin_kind != "declared":
        return f"Source relative · {origin.data_source_id}"
    if view.run_origin_ts_utc is not None:
        return "Run relative"
    if origin.kind == "sample_collection":
        return f"Sample relative · {descriptor.acquisition.run_id}"
    return f"Native hours · {descriptor.acquisition.id}"


def _online_column(
    data: ExcelData,
    channel: StoredChannel,
    catalog: str,
    view: SeriesView,
    index: int,
    reported: bool,
) -> tuple[int, str]:
    identity, entry = _channel_series_metadata(channel, catalog, view, reported=reported)
    descriptor = SeriesDescriptor.model_validate_json(entry[-1])
    name = channel.channel.variable_display_name
    label = series_label(
        descriptor,
        name,
        channel.channel.column_name,
        "As reported" if reported else None,
    )
    metric = name if reported and name is not None else channel.metric_code
    series = ExcelSeries(index, metric, descriptor.unit_symbol, " · ".join(identity), label)
    return data.column("Online", series), series_frame(descriptor)


def raw_readings(
    data: ExcelData, db: Session, run: Run, index: int, fingerprints: dict[str, str], catalog: str
) -> Iterator[tuple[Any, ...]]:
    channels = db.scalars(
        select(MeasurementChannel.id)
        .where(
            MeasurementChannel.run_id == run.id, MeasurementChannel.workspace_id == run.workspace_id
        )
        .order_by(
            MeasurementChannel.acquisition_id,
            MeasurementChannel.data_source_id,
            MeasurementChannel.column_name,
            MeasurementChannel.chunk_no,
        )
    )
    view = SeriesView(
        frame="run_relative", run_origin_ts_utc=run.origin_ts_utc, run_origin_kind=run.origin_kind
    )
    # Above the tidy limit, aligned columns need only one time vector and eight
    # bytes per reading. A repeat, gap or exclusion needs the ordinary row pivot.
    aligned = data.notice is not None and len(data.summary) == 1
    grid = None
    for ids in batched(channels, 16, strict=False):
        for channel in fetch_stored_channels(
            db, run.workspace_id, run_ids=[run.id], channel_ids=ids, include_unmapped=True
        ):
            reasons = point_reasons(channel, fingerprints)
            columns: dict[bool, tuple[int, str]] = {}
            if aligned and not reasons.any():
                column, frame = _online_column(data, channel, catalog, view, index, False)
                columns[False] = column, frame
                hours = channel.time_hours
                if grid is None:
                    grid = OnlineGrid(frame, hours, [])
                if (
                    frame == grid.frame
                    and column == len(grid.columns)
                    and np.array_equal(grid.hours, hours)
                    and np.all(hours[1:] > hours[:-1])
                    and np.isfinite(channel.value).all()
                    and not (channel.quality == CHANNEL_QUALITY_CODES.index("bad")).any()
                ):
                    grid.columns.append(channel.value)
                    continue
            if grid is not None:
                grid.spill(data.spool)
                grid = None
            aligned = False
            values = _export_values(channel, reasons)
            for i, hour in enumerate(channel.time_hours):
                instant = int(channel.instants[i])
                value = float(values[i])
                reason = reasons[i] or ("unavailable" if not isfinite(value) else None)
                reported = reason in REPORTABLE_REASONS
                if reported not in columns:
                    columns[reported] = _online_column(
                        data, channel, catalog, view, index, reported
                    )
                column, frame = columns[reported]
                yield (
                    "Online",
                    column,
                    frame,
                    float(hour),
                    None if instant == NO_INSTANT else instant,
                    value if isfinite(value) and (reason is None or reported) else None,
                    CHANNEL_QUALITY_CODES[channel.quality[i]],
                    int(channel.row_index[i]),
                    reason,
                    None,
                    None,
                    None,
                    None,
                    None,
                )
    data.online_grid = grid
    for sample_id, reading in readings_by_sample(db, run.id):
        series = ExcelSeries(
            index,
            reading.name,
            reading.unit,
            f"{reading.data_source_id} · {reading.field}",
            "As reported",
        )
        yield (
            "Offline",
            data.column("Offline", series),
            f"Untimed · {run.id}",
            None,
            None,
            reading.value,
            reading.quality,
            reading.sample_code,
            "sample_time_missing",
            reading.value,
            reading.unit,
            None,
            str(sample_id),
            None,
        )
    for sample_id, repeat, assay in assay_export_rows(db, run):
        sample, hour, stamp, metric, _, unit, value, quality = assay[:8]
        method, key, description = assay[8], assay[11], assay[12]
        desc = SeriesDescriptor.model_validate_json(description) if description else None
        label = series_label(desc) if desc else method or "unresolved"
        column = data.column("Offline", ExcelSeries(index, metric, unit, key or label, label))
        yield (
            "Offline",
            column,
            series_frame(desc) if desc else f"Unresolved · {run.id}",
            hour,
            (stamp - EPOCH) // MICROSECOND if stamp else None,
            value,
            quality,
            sample,
            assay[14],
            assay[16],
            assay[15],
            assay[17],
            str(sample_id),
            repeat,
        )
