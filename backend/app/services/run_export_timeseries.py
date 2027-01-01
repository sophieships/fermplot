"""Time-series Shape E export stage (`series.csv` + lean `timeseries.csv`)."""

from __future__ import annotations

import io
from collections import defaultdict
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.ph_calibration import outside_calibrated_span, ph_span
from app.models.domain import CHANNEL_QUALITY_CODES, MeasurementChannel, MeasurementType, Run
from app.portable.fermplot.workspace_bundle_models import (
    SERIES_HEADER as SERIES_HEADER,
)
from app.portable.fermplot.workspace_bundle_models import (
    TIMESERIES_HEADER as TIMESERIES_HEADER,
)
from app.schemas.auth import Principal
from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView
from app.services.channel_fetch import (
    CHANNEL_CODE,
    StoredChannel,
    fetch_stored_channels,
)
from app.services.channel_series import point_reasons
from app.services.csv_safety import SafeCsvWriter
from app.services.measurement_channels import CHUNK_POINTS
from app.services.reported_values import reported_values
from app.services.scientific_catalog import (
    scientific_catalog_fingerprint,
    unit_evidence_fingerprints,
)
from app.services.scientific_eligibility import REPORTABLE_REASONS

ROW_BATCH = 1000
# Bound metadata prefetch even when a run has many short channels.
MAX_METRICS_PER_BATCH = 16

type _SeriesIdentity = tuple[str, str, str, str]
type _SeriesEntry = tuple[str, str, str | None, Any, str, Any, str, str]
_NEG_INF = float("-inf")


def channel_metrics(db: Session, run: Run) -> list[tuple[str, int | None]]:
    """Return distinct (metric_code, measurement_type_version) pairs present on the run."""
    return [
        (code, version)
        for code, version in db.query(
            MeasurementType.code, MeasurementChannel.measurement_type_version
        )
        .select_from(MeasurementChannel)
        .join(MeasurementType, MeasurementChannel.measurement_type_id == MeasurementType.id)
        .filter(MeasurementChannel.run_id == run.id)
        .distinct()
        .order_by(MeasurementType.code, MeasurementChannel.measurement_type_version)
    ]


def metric_versions(db: Session, run: Run) -> list[dict[str, Any]]:
    """Return sorted manifest metric_versions entries for the run's timeseries channels."""
    return [
        {"metric_code": code, "metric_version": version}
        for code, version in sorted(
            channel_metrics(db, run), key=lambda row: (str(row[0]), str(row[1]))
        )
    ]


def _csv_fields(*fields: object) -> str:
    stream = io.StringIO(newline="")
    SafeCsvWriter(stream).writerow(fields)
    return stream.getvalue().removesuffix("\r\n")


def _metric_groups(db: Session, run: Run) -> Iterator[list[str]]:
    counts = db.execute(
        select(CHANNEL_CODE, func.sum(MeasurementChannel.point_count))
        .select_from(MeasurementChannel)
        .outerjoin(MeasurementType, MeasurementType.id == MeasurementChannel.measurement_type_id)
        .where(MeasurementChannel.run_id == run.id)
        .group_by(CHANNEL_CODE)
        .order_by(CHANNEL_CODE)
    )
    # Sorting interleaved acquisitions needs the whole metric. A larger metric
    # still travels alone so batching small ones never adds to its peak memory.
    codes: list[str] = []
    points = 0
    for code, count in counts:
        if codes and (points + count > CHUNK_POINTS or len(codes) == MAX_METRICS_PER_BATCH):
            yield codes
            codes = []
            points = 0
        codes.append(code)
        points += count
    if codes:
        yield codes


def iter_timeseries_batches(
    db: Session,
    actor: Principal,
    run: Run,
    series_rows: list[tuple[Any, ...]],
) -> Iterator[str]:
    """Yield formatted ``timeseries.csv`` batches in metric order and populate ``series_rows``.

    Assigns deterministic ``series_key`` values (``s1``, ``s2``, ...) in first-appearance order
    keyed by ``(series_id, data_source_id, column_name, variable_display_name)``.
    """
    catalog = scientific_catalog_fingerprint(db)
    unit_fingerprints = unit_evidence_fingerprints(db)
    workspace_id = active_workspace(actor).id
    view = SeriesView(
        frame="run_relative", run_origin_ts_utc=run.origin_ts_utc, run_origin_kind=run.origin_kind
    )
    series_keys: dict[_SeriesIdentity, tuple[str, str]] = {}
    reason_csv: dict[str | None, str] = {None: ""}

    def register_series(identity: _SeriesIdentity, entry: _SeriesEntry) -> str:
        cached = series_keys.get(identity)
        if cached is not None:
            return cached[1]
        series_key = f"s{len(series_keys) + 1}"
        code, _display, unit, *_rest = entry
        prefix = _csv_fields(series_key, code, unit)
        series_keys[identity] = (series_key, prefix)
        series_rows.append((series_key, *entry))
        return prefix

    for codes in _metric_groups(db, run):
        by_code: dict[str, list[StoredChannel]] = defaultdict(list)
        for channel in fetch_stored_channels(
            db, workspace_id, run_ids=[run.id], metric_codes=codes, include_unmapped=True
        ):
            by_code[channel.metric_code].append(channel)
        for code in codes:
            yield from _metric_batches(
                by_code[code],
                unit_fingerprints,
                catalog,
                view,
                ph_span(code, run.ph_calibration_buffers),
                register_series,
                reason_csv,
            )


def _format_float(value: float) -> str:
    return "'-inf" if value == _NEG_INF else str(value)


def _format_reason(reason: str | None, cache: dict[str | None, str]) -> str:
    rendered = cache.get(reason)
    if rendered is None:
        rendered = _csv_fields(reason)
        cache[reason] = rendered
    return rendered


def _is_sorted_single_channel(stored: StoredChannel) -> bool:
    times = stored.time_hours
    if times.size <= 1:
        return True
    if np.isnan(times).any():
        return False
    rows = stored.row_index
    return bool(
        np.all((times[:-1] < times[1:]) | ((times[:-1] == times[1:]) & (rows[:-1] <= rows[1:])))
    )


def _metric_batches(
    channels: list[StoredChannel],
    unit_fingerprints: dict[str, str],
    catalog: str,
    view: SeriesView,
    span: tuple[Decimal, Decimal] | None,
    register_series: Callable[[_SeriesIdentity, _SeriesEntry], str],
    reason_csv: dict[str | None, str],
) -> Iterator[str]:
    """Yield formatted CSV batches ordered by acquisition, time, data source, row and column."""
    if not channels:
        return
    if len(channels) == 1:
        stored = channels[0]
        if stored.row_index.size == 0:
            return
        if not point_reasons(stored, unit_fingerprints).any():
            yield from _single_channel_batches(stored, catalog, view, span, register_series)
            return

    sizes = [stored.row_index.size for stored in channels]
    if not any(sizes):
        return
    owner = np.repeat(np.arange(len(channels), dtype=np.intp), sizes)
    acquisitions = sorted({stored.channel.acquisition_id for stored in channels})
    sources = sorted({str(stored.channel.data_source_id) for stored in channels})
    columns = sorted({stored.channel.column_name for stored in channels})
    rank = np.array(
        [
            (
                acquisitions.index(stored.channel.acquisition_id),
                sources.index(str(stored.channel.data_source_id)),
                columns.index(stored.channel.column_name),
            )
            for stored in channels
        ],
        dtype=np.intp,
    )[owner]
    all_times = np.concatenate([stored.time_hours for stored in channels])
    all_rows = np.concatenate([stored.row_index for stored in channels])
    order = np.lexsort((rank[:, 2], all_rows, rank[:, 1], all_times, rank[:, 0]))
    reasons_by_channel = [point_reasons(stored, unit_fingerprints) for stored in channels]
    all_values = np.concatenate(
        [
            _export_values(stored, reasons)
            for stored, reasons in zip(channels, reasons_by_channel, strict=True)
        ]
    )
    all_qualities = np.concatenate([stored.quality for stored in channels])
    all_reasons = np.concatenate(reasons_by_channel)
    all_unavailable = (
        np.concatenate([stored.unavailable for stored in channels]) if span is not None else None
    )
    prefixes: dict[tuple[int, bool], str] = {}
    quality_codes = CHANNEL_QUALITY_CODES

    total = order.size
    for start in range(0, total, ROW_BATCH):
        idx = order[start : min(start + ROW_BATCH, total)]
        owners = owner[idx].tolist()
        t_list = all_times[idx].tolist()
        v_list = all_values[idx].tolist()
        q_list = all_qualities[idx].tolist()
        r_list = all_rows[idx].tolist()
        reason_list = all_reasons[idx].tolist()
        unavail_list = all_unavailable[idx].tolist() if all_unavailable is not None else None
        batch: list[str] = []
        for pos, (ch_index, t, v, q, ridx, reason) in enumerate(
            zip(owners, t_list, v_list, q_list, r_list, reason_list, strict=True)
        ):
            reported = reason in REPORTABLE_REASONS
            key = (ch_index, reported)
            if key not in prefixes:
                prefixes[key] = register_series(
                    *_channel_series_metadata(channels[ch_index], catalog, view, reported=reported)
                )
            prefix = prefixes[key]
            t_str = _format_float(t)
            if reason is None:
                v_str = _format_float(v)
                note = (
                    outside_calibrated_span(v, span)
                    if span is not None and unavail_list is not None and not unavail_list[pos]
                    else None
                )
                note_str = _csv_fields(f"[{note.model_dump_json()}]") if note is not None else ""
                r_str = ""
            else:
                v_str = _format_float(v) if reason in REPORTABLE_REASONS and np.isfinite(v) else ""
                note_str = ""
                r_str = _format_reason(reason, reason_csv)
            batch.append(
                f"{prefix},{t_str},{v_str},{quality_codes[q]},{ridx},{r_str},{note_str}\r\n"
            )
        yield "".join(batch)


def _single_channel_batches(
    stored: StoredChannel,
    catalog: str,
    view: SeriesView,
    span: tuple[Decimal, Decimal] | None,
    register_series: Callable[[_SeriesIdentity, _SeriesEntry], str],
) -> Iterator[str]:
    prefix = register_series(*_channel_series_metadata(stored, catalog, view))
    times = stored.time_hours
    values = stored.value
    qualities = stored.quality
    rows = stored.row_index
    unavailable = stored.unavailable if span is not None else None
    if not _is_sorted_single_channel(stored):
        order = np.lexsort((rows, times))
        times = times[order]
        values = values[order]
        qualities = qualities[order]
        rows = rows[order]
        if unavailable is not None:
            unavailable = unavailable[order]

    quality_codes = CHANNEL_QUALITY_CODES
    total = rows.size
    for start in range(0, total, ROW_BATCH):
        stop = min(start + ROW_BATCH, total)
        t_list = times[start:stop].tolist()
        v_list = values[start:stop].tolist()
        q_list = qualities[start:stop].tolist()
        r_list = rows[start:stop].tolist()
        if span is None:
            if np.isneginf(times[start:stop]).any() or np.isneginf(values[start:stop]).any():
                yield "".join(
                    f"{prefix},{_format_float(t)},{_format_float(v)},{quality_codes[q]},{ridx},,\r\n"
                    for t, v, q, ridx in zip(t_list, v_list, q_list, r_list, strict=True)
                )
            else:
                yield "".join(
                    f"{prefix},{t},{v},{quality_codes[q]},{ridx},,\r\n"
                    for t, v, q, ridx in zip(t_list, v_list, q_list, r_list, strict=True)
                )
            continue

        lines: list[str] = []
        for idx, (t, v, q, ridx) in enumerate(
            zip(t_list, v_list, q_list, r_list, strict=True), start
        ):
            note = (
                outside_calibrated_span(v, span)
                if unavailable is not None and not unavailable[idx]
                else None
            )
            note_str = _csv_fields(f"[{note.model_dump_json()}]") if note is not None else ""
            lines.append(
                f"{prefix},{_format_float(t)},{_format_float(v)},{quality_codes[q]},{ridx},,{note_str}\r\n"
            )
        yield "".join(lines)


def _export_values(stored: StoredChannel, reasons: np.ndarray) -> np.ndarray:
    if not REPORTABLE_REASONS.intersection(reasons.tolist()):
        return stored.value
    raw = reported_values(stored)
    return np.where(reasons == None, stored.value, np.nan if raw is None else raw)  # noqa: E711 - elementwise


def _channel_series_metadata(
    stored: StoredChannel, catalog: str, view: SeriesView, *, reported: bool = False
) -> tuple[_SeriesIdentity, _SeriesEntry]:
    channel = stored.channel
    descriptor = SeriesDescriptor(
        acquisition=AcquisitionRead.model_validate(stored.acquisition),
        metric_id=channel.measurement_type_id,
        metric_version=channel.measurement_type_version,
        reported_segment_id=channel.acquisition_source_segment_id if reported else None,
        unit_id=channel.source_unit_id if reported else channel.unit_id,
        unit_symbol=stored.reported_unit if reported else stored.unit,
        method=stored.method,
        basis=stored.basis,
        catalog_fingerprint=catalog,
        view=view,
    )
    series_id = descriptor.series_id()
    display = channel.variable_display_name or stored.metric_name or stored.metric_code
    identity: _SeriesIdentity = (
        series_id,
        str(channel.data_source_id),
        channel.column_name,
        display,
    )
    entry: _SeriesEntry = (
        stored.metric_code,
        display,
        descriptor.unit_symbol,
        channel.acquisition_id,
        series_id,
        channel.data_source_id,
        channel.column_name,
        descriptor.model_dump_json(),
    )
    return identity, entry
