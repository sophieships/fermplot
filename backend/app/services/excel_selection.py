"""Collect workbook rows using the run bundle, matrix and comparison read paths."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from itertools import batched
from math import isfinite
from typing import Any
from uuid import UUID

import numpy as np
from pydantic import MISSING
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    Acquisition,
    AssayResult,
    ExperimentResponseDefinition,
    MeasurementChannel,
    Run,
)
from app.schemas.auth import Principal
from app.schemas.prepared_study import PreparedSelection, PreparedStudy
from app.schemas.run_series import RunComparisonAssaySeries
from app.schemas.runs import RunComparisonRequest, RunComparisonResponse, RunComparisonTimeResult
from app.schemas.series import SeriesDescriptor, SeriesView
from app.schemas.vessels import ScaleMetric
from app.services.assay_reads import assay_projection
from app.services.channel_fetch import EPOCH, MICROSECOND, NO_INSTANT, fetch_stored_channels
from app.services.channel_series import point_reasons
from app.services.excel import ExcelData, ExcelSeries, OnlineGrid
from app.services.excel_study import add_study, label_with_unit
from app.services.prepared_study import prepare_cohort
from app.services.run_comparison import build_run_comparison, run_summary_from_model
from app.services.run_export import _event_rows, assay_export_rows
from app.services.run_export_timeseries import _channel_series_metadata
from app.services.scale_windows import read_scale_window
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.series_queries import resolve_series_scope

MAX_READINGS = 1_500_000
MAX_TIDY_ONLINE = 300_000
MAX_OFFLINE = 50_000


def _check_count(data: ExcelData, db: Session, run_ids: list[str]) -> None:
    online = (
        select(func.coalesce(func.sum(MeasurementChannel.point_count), 0))
        .where(MeasurementChannel.run_id.in_(run_ids))
        .scalar_subquery()
    )
    offline = (
        select(func.count())
        .select_from(AssayResult)
        .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
        .where(AssayResult.run_id.in_(run_ids), ~assay_projection())
        .scalar_subquery()
    )
    _limit(data, *db.execute(select(online, offline)).one())


def _limit(data: ExcelData, online: int, offline: int) -> None:
    if online + offline > MAX_READINGS or offline > MAX_OFFLINE:
        raise Refusal(
            RefusalKind.TOO_LARGE,
            "excel_reading_limit",
            message=f"Excel supports up to {MAX_READINGS:,} readings per download, "
            f"including up to {MAX_OFFLINE:,} offline. "
            "Select fewer runs or download the run bundles for CSV.",
        )

    if online > MAX_TIDY_ONLINE:
        data.notice = (
            f"Online tidy omitted above {MAX_TIDY_ONLINE:,} online readings. "
            "For full rows, choose Export bundle > Time series (timeseries.csv) on each run."
        )
        data.about.append(("Online tidy", data.notice))


def _series_label(descriptor: SeriesDescriptor, *fields: str | None) -> str:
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


def _frame(descriptor: SeriesDescriptor) -> str:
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


def _raw(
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
            db, run.workspace_id, run_ids=[run.id], channel_ids=ids, include_source_value=False
        ):
            identity, entry = _channel_series_metadata(channel, catalog, view)
            descriptor = SeriesDescriptor.model_validate_json(entry[-1])
            label = _series_label(
                descriptor, channel.channel.variable_display_name, channel.channel.column_name
            )
            column = data.column(
                "Online",
                ExcelSeries(index, channel.metric_code, channel.unit, " · ".join(identity), label),
            )
            frame = _frame(descriptor)
            reasons = point_reasons(channel, fingerprints)
            if aligned:
                hours = channel.time_hours
                if grid is None:
                    grid = OnlineGrid(frame, hours, [])
                if (
                    frame == grid.frame
                    and column == len(grid.columns)
                    and np.array_equal(grid.hours, hours)
                    and np.all(hours[1:] > hours[:-1])
                    and np.isfinite(channel.value).all()
                    and not reasons.any()
                    and not (channel.quality == CHANNEL_QUALITY_CODES.index("bad")).any()
                ):
                    grid.columns.append(channel.value)
                    continue
                grid.spill(data.spool)
                grid = None
                aligned = False
            for i, hour in enumerate(channel.time_hours):
                instant = int(channel.instants[i])
                value = float(channel.value[i])
                reason = reasons[i] or ("unavailable" if not isfinite(value) else None)
                yield (
                    "Online",
                    column,
                    frame,
                    float(hour),
                    None if instant == NO_INSTANT else instant,
                    None if reason is not None else value,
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
    for sample_id, repeat, assay in assay_export_rows(db, run):
        sample, hour, stamp, metric, _, unit, value, quality = assay[:8]
        method, key, description = assay[8], assay[11], assay[12]
        desc = SeriesDescriptor.model_validate_json(description) if description else None
        label = _series_label(desc) if desc else method or "unresolved"
        column = data.column("Offline", ExcelSeries(index, metric, unit, key or label, label))
        yield (
            "Offline",
            column,
            _frame(desc) if desc else f"Unresolved · {run.id}",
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


def _comparison(
    db: Session, data: ExcelData, response: RunComparisonResponse, positions: dict[str, int]
) -> None:
    data.clock = response.alignment.mode == "absolute"
    data.about.extend(
        [
            ("Calculation version", response.calculation_version),
            ("Fingerprint", response.fingerprint),
        ]
    )
    data.settings(
        "Comparison",
        response.request.model_dump(
            mode="json",
            exclude_none=True,
            exclude={"run_ids", "expected_revisions", "expected_catalog_fingerprint"},
        ),
    )
    data.settings("Alignment", response.alignment.model_dump(mode="json"))
    names = {key: data.summary[i]["Run"] for key, i in positions.items()}
    treatments = (
        {t.id: t.label for t in response.treatments} if response.treatments is not MISSING else {}
    )
    for warning in response.warnings:
        data.about.append(("Warning", warning.message))
    for missing in response.missing_series:
        data.exclusions.append((names[missing.run_id], missing.variable_name, missing.reason, None))
    for quality in response.quality_exclusions:
        data.exclusions.append(
            (names[quality.run_id], quality.variable_name, quality.quality, quality.count)
        )
    for excluded in response.eligibility_exclusions:
        data.exclusions.append(
            (
                names[str(excluded.run_id)],
                excluded.variable_name,
                excluded.ineligibility_reason,
                excluded.count,
            )
        )
    for item in response.at_time_results:
        label = (
            names[item.run_id]
            if isinstance(item, RunComparisonTimeResult)
            else treatments[item.treatment_id]
        )
        data.settings(f"At time · {label}", item.model_dump(mode="json", exclude_none=True))
        if isinstance(item, RunComparisonTimeResult):
            data.summary[positions[item.run_id]][
                label_with_unit(f"{item.metric_code} at {item.requested_hours:g} h", item.unit)
            ] = item.value
    series_list = [
        *(response.series if response.series is not MISSING else []),
        *response.assay_series,
    ]
    offline = sum(len(s.values) for s in response.assay_series)
    _limit(data, sum(len(s.values) for s in series_list) - offline, offline)
    manual = [
        origin.entry_id
        for s in response.assay_series
        for origin in s.observation_origins
        if origin.kind == "manual_entry"
    ]
    repeats = (
        dict(
            db.execute(
                select(AssayResult.id, AssayResult.repeat_ordinal).where(
                    AssayResult.run_id.in_(positions.keys()), AssayResult.id.in_(manual)
                )
            ).all()
        )
        if manual
        else {}
    )

    def repeat(series: RunComparisonAssaySeries, i: int) -> int | None:
        origin = series.observation_origins[i]
        if origin.kind == "manual_entry":
            return repeats.get(origin.entry_id)
        return origin.repeat_ordinal if origin.kind == "assay_result" else None

    for series in series_list:
        index = positions[series.run_id]
        key = series.series_id
        frame = _frame(series.descriptor)
        if series.downsampled:
            data.about.append(
                (
                    key,
                    f"{len(series.values)} of {series.original_point_count} retained",
                )
            )
        kind = "Offline" if isinstance(series, RunComparisonAssaySeries) else "Online"
        origins = series.observation_origins
        sources = origins if isinstance(origins, list) else [origins]
        probes = dict.fromkeys(
            origin.column_name for origin in sources if origin.kind == "source_cell"
        )
        column = data.column(
            kind,
            ExcelSeries(
                index,
                series.variable_name,
                series.unit,
                key,
                _series_label(series.descriptor, *probes, series.variable_display_name),
                series.original_point_count if series.downsampled else None,
            ),
        )
        data.add(
            (
                kind,
                column,
                frame,
                series.source_time_hours[i] if data.clock else series.times[i],
                (stamp - EPOCH) // MICROSECOND if stamp else None,
                series.values[i],
                series.qualities[i],
                series.sample_codes[i] if isinstance(series, RunComparisonAssaySeries) else None,
                None,
                None,
                None,
                None,
                str(series.sample_ids[i]) if isinstance(series, RunComparisonAssaySeries) else None,
                repeat(series, i) if isinstance(series, RunComparisonAssaySeries) else None,
            )
            for i, stamp in enumerate(series.timestamps)
        )
    if (
        response.treatments is not MISSING
        and response.treatment_grids is not MISSING
        and response.treatment_series is not MISSING
    ):
        grids = {grid.panel_id: grid for grid in response.treatment_grids}
        for treatment in response.treatments:
            for run in treatment.run_ids:
                data.summary[positions[str(run)]]["Treatment"] = treatment.label
        for line in response.treatment_series:
            grid = grids[line.panel_id]
            for omitted in line.excluded_runs:
                data.exclusions.append(
                    (names[str(omitted.run_id)], grid.panel.metric_code, omitted.reason, None)
                )
            for i, hour in enumerate(grid.times):
                data.comparison.append(
                    (
                        treatments[line.treatment_id],
                        grid.panel.source_kind,
                        grid.panel.metric_code,
                        grid.panel.unit_symbol,
                        grid.panel.method,
                        grid.panel.basis,
                        grid.panel.metric_version,
                        hour,
                        line.n[i],
                        line.mean[i],
                        line.sd[i],
                        line.min[i],
                        line.max[i],
                    )
                )


def collect_excel(
    data: ExcelData,
    db: Session,
    actor: Principal,
    selection: list[UUID] | RunComparisonRequest | PreparedStudy,
    *,
    omit_scale: list[ScaleMetric] | None = None,
) -> list[str]:
    workspace = active_workspace(actor).id
    comparison = None
    if isinstance(selection, RunComparisonRequest):
        if selection.group_by == "treatment" and not selection.include_members:
            selection = selection.model_copy(update={"include_members": True})
            data.about.append(
                ("Members", "Individual readings included alongside treatment lines.")
            )
        comparison = build_run_comparison(db, actor, selection, missing_code="not_found").response
        run_ids = selection.run_ids
    elif isinstance(selection, PreparedStudy):
        run_ids = [str(row.id) for row in selection.rows]
    else:
        run_ids = [str(identity) for identity in selection]
    scope = resolve_series_scope(db, actor, run_ids, missing_code="not_found")
    if comparison is None:
        _check_count(data, db, run_ids)
    data.about.append(("Catalog fingerprint", scope.catalog_fingerprint))
    names = Counter(run.name for run in scope.runs)
    rows = {}
    experiments: dict[UUID, list[UUID]] = defaultdict(list)
    for run in scope.runs:
        info = run_summary_from_model(run)
        label = run.name if names[run.name] == 1 else f"{run.name} · {run.id}"
        rows[run.id] = {
            "Run": label,
            "Status": run.status,
            "Start (UTC)": run.run_start_ts_utc,
            "End (UTC)": run.run_end_ts_utc,
            "Created (UTC)": run.created_at,
            "Origin (UTC)": run.origin_ts_utc,
            "Duration (h)": run.duration_hours,
            "Scale (L)": info.scale_l,
            "Organism": info.organism,
            "Strain": run.strain,
            "Product": info.product,
            "Mode": run.operation_mode,
            "Run ID": run.id,
            "Revision": run.data_revision,
            "Experiment ID": run.experiment_id,
        }
        if run.scale_window is not None and not isinstance(selection, PreparedStudy):
            scale = read_scale_window(db, actor, run, catalog_fingerprint=scope.catalog_fingerprint)
            means = [m for m in scale.means if m.metric not in (omit_scale or ())]
            if scale.window is not None and means:
                row = rows[run.id]
                row["Vessel"] = scale.vessel_name
                row["Equipment start (h)"] = scale.window.start_hours
                row["Equipment end (h)"] = scale.window.end_hours
                for mean in means:
                    key = label_with_unit(mean.label, None if mean.unit == "1" else mean.unit)
                    row[key] = mean.value if mean.value is not None else mean.reason
                row["Equipment skipped readings"] = (
                    " · ".join(f"{m.label} {m.skipped}" for m in means if m.skipped) or None
                )
                row["Equipment method"] = "Time-weighted means of derived readings (trapezoids)"
                row["Equipment assumptions"] = " · ".join(scale.assumptions)
                row["Equipment warning"] = scale.warning
        if run.experiment_id:
            experiments[run.experiment_id].append(run.id)
        for event in _event_rows(db, run):
            data.events.append((label, event[1], event[2], event[6], event[9], event[3]))
    data.summary = list(rows.values())
    if isinstance(selection, PreparedStudy):
        add_study(data, db, selection, rows, multiple=False)
    else:
        for experiment, ids in experiments.items():
            definition = ExperimentResponseDefinition
            responses = list(
                db.scalars(
                    select(definition.id)
                    .where(
                        definition.workspace_id == workspace,
                        definition.experiment_id == experiment,
                        definition.retired_at.is_(None),
                    )
                    .order_by(definition.position)
                )
            )
            matrix = prepare_cohort(
                db,
                workspace,
                experiment,
                PreparedSelection(run_ids=ids, response_ids=responses or None),
            )
            add_study(data, db, matrix, rows, multiple=len(experiments) > 1)
    if comparison:
        _comparison(db, data, comparison, {key: i for i, key in enumerate(run_ids)})
    else:
        fingerprints = unit_evidence_fingerprints(db)
        data.about.append(
            (
                "Readings",
                "Run-relative hours, all qualities, overrides and canonical assay values.",
            )
        )
        for index, run in enumerate(scope.runs):
            data.add(_raw(data, db, run, index, fingerprints, scope.catalog_rows_fingerprint))
    return run_ids
