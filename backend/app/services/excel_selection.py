"""Collect workbook rows using the run bundle, matrix and comparison read paths."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from itertools import batched
from math import isfinite
from typing import Any
from uuid import UUID

from pydantic import MISSING
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    ExperimentResponseDefinition,
    MeasurementChannel,
    Run,
    Unit,
)
from app.schemas.auth import Principal
from app.schemas.prepared_study import PreparedSelection, PreparedStudy
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.run_series import RunComparisonAssaySeries
from app.schemas.runs import RunComparisonRequest, RunComparisonResponse, RunComparisonTimeResult
from app.services.channel_fetch import EPOCH, MICROSECOND, NO_INSTANT, fetch_stored_channels
from app.services.channel_series import point_reasons
from app.services.excel import ExcelData
from app.services.prepared_study import prepare_cohort
from app.services.run_comparison import build_run_comparison, run_summary_from_model
from app.services.run_export import _assay_rows, _event_rows
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.series_queries import resolve_series_scope


def _label(name: str, unit: str | None) -> str:
    return f"{name} ({unit})" if unit is not None else name


def _study(
    data: ExcelData, db: Session, matrix: PreparedStudy, rows: dict[UUID, dict[str, Any]]
) -> None:
    data.about.extend(
        [
            ("Experiment", matrix.experiment_name),
            ("Selection", matrix.selection.model_dump_json()),
            ("Runs in scope", len(matrix.resolved_run_ids)),
            ("Runs exported", len(matrix.rows)),
        ]
    )
    if matrix.filter_coverage:
        data.about.extend(
            ("Filtered out", item.model_dump_json()) for item in matrix.filter_coverage.exclusions
        )
    labels = {item.id: item.label for item in matrix.responses}
    symbols = dict(
        db.execute(
            select(Unit.id, Unit.symbol).where(
                Unit.id.in_(
                    {
                        condition.unit_id
                        for member in matrix.rows
                        if member.unit
                        for condition in member.unit.conditions
                        if condition.unit_id is not None
                    }
                )
            )
        ).all()
    )
    for spec in matrix.specs:
        data.about.append((labels[spec.response_id], spec.model_dump_json()))
    for member in matrix.rows:
        row = rows[member.id]
        if unit := member.unit:
            row.update(
                {
                    "Design unit": unit.label,
                    "Block": unit.block_label,
                    "Whole plot": unit.whole_plot_label,
                    "Replicate group": unit.replicate_group,
                    "Design role": unit.design_role,
                }
            )
            for condition in unit.conditions:
                symbol = symbols[condition.unit_id] if condition.unit_id else None
                name = _label(f"{condition.factor_name} · {condition.kind}", symbol)
                row[name] = (
                    float(condition.value_numeric)
                    if condition.value_numeric is not None
                    else condition.value_categorical
                )
        for cell in member.cells:
            scalar = cell.scalar
            symbol = None
            if isinstance(scalar, RetainedBalanceResult):
                symbol = scalar.unit
            elif cell.evidence and cell.evidence.output_unit:
                symbol = cell.evidence.output_unit.symbol
            label = _label(f"Response · {labels[cell.response_id]}", symbol)
            row[label] = scalar.value if scalar else None
            row[f"{label} · status"] = (
                f"{cell.freshness} · {scalar.outcome if scalar else cell.unavailable_reason}"
            )
            data.about.append((f"{row['Run']} — {label}", cell.model_dump_json(exclude_none=True)))


def _raw(
    db: Session, run: Run, index: int, fingerprints: dict[str, str]
) -> Iterator[tuple[Any, ...]]:
    channels = db.scalars(
        select(MeasurementChannel.id)
        .where(
            MeasurementChannel.run_id == run.id, MeasurementChannel.workspace_id == run.workspace_id
        )
        .order_by(MeasurementChannel.id)
    )
    for ids in batched(channels, 16, strict=False):
        for channel in fetch_stored_channels(
            db, run.workspace_id, run_ids=[run.id], channel_ids=ids, include_source_value=False
        ):
            series = str(channel.channel.acquisition_id)
            reasons = point_reasons(channel, fingerprints)
            for i, hour in enumerate(channel.time_hours):
                instant = int(channel.instants[i])
                stamp = (
                    None if instant == NO_INSTANT else (EPOCH + instant * MICROSECOND).isoformat()
                )
                value = float(channel.value[i])
                reason = reasons[i] or ("unavailable" if not isfinite(value) else None)
                yield (
                    "Online",
                    index,
                    channel.metric_code,
                    channel.unit,
                    "run_relative",
                    float(hour),
                    stamp,
                    None if reason is not None else value,
                    CHANNEL_QUALITY_CODES[channel.quality[i]],
                    int(channel.row_index[i]),
                    reason,
                    series,
                )
    for assay in _assay_rows(db, run):
        sample, hour, stamp, metric, _, unit, value, quality = assay[:8]
        yield (
            "Offline",
            index,
            metric,
            unit,
            "run_relative",
            hour,
            stamp.isoformat() if stamp else None,
            value,
            quality,
            sample,
            assay[14] or assay[17],
            assay[11],
        )


def _comparison(
    data: ExcelData, response: RunComparisonResponse, positions: dict[str, int]
) -> None:
    data.clock = response.alignment.mode == "absolute"
    data.about.extend(
        [
            ("Comparison", response.request.model_dump_json()),
            ("Calculation version", response.calculation_version),
            ("Fingerprint", response.fingerprint),
            ("Alignment", response.alignment.model_dump_json()),
        ]
    )
    for item in [
        *response.warnings,
        *response.missing_series,
        *response.quality_exclusions,
        *response.eligibility_exclusions,
        *response.at_time_results,
    ]:
        data.about.append((type(item).__name__, item.model_dump_json()))
        if isinstance(item, RunComparisonTimeResult):
            data.summary[positions[item.run_id]][
                _label(f"{item.metric_code} at {item.requested_hours:g} h", item.unit)
            ] = item.value
    for series in [
        *(response.series if response.series is not MISSING else []),
        *response.assay_series,
    ]:
        index = positions[series.run_id]
        key = series.series_id
        data.about.append((key, series.descriptor.model_dump_json()))
        if series.downsampled:
            data.about.append(
                (
                    key,
                    f"{len(series.values)} of {series.original_point_count} retained",
                )
            )
        offline = isinstance(series, RunComparisonAssaySeries)
        data.add(
            (
                "Offline" if offline else "Online",
                index,
                series.variable_name,
                series.unit,
                series.frame,
                series.times[i],
                stamp.isoformat() if stamp else None,
                series.values[i],
                series.qualities[i],
                series.sample_codes[i] if isinstance(series, RunComparisonAssaySeries) else None,
                None,
                key,
            )
            for i, stamp in enumerate(series.timestamps)
        )
    if (
        response.treatments is not MISSING
        and response.treatment_grids is not MISSING
        and response.treatment_series is not MISSING
    ):
        grids = {grid.panel_id: grid for grid in response.treatment_grids}
        names = {t.id: t.label for t in response.treatments}
        for line in response.treatment_series:
            grid = grids[line.panel_id]
            data.about.extend(
                (names[line.treatment_id], e.model_dump_json()) for e in line.excluded_runs
            )
            for i, hour in enumerate(grid.times):
                data.comparison.append(
                    (
                        names[line.treatment_id],
                        grid.panel.metric_code,
                        grid.panel.unit_symbol,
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
        if run.experiment_id:
            experiments[run.experiment_id].append(run.id)
        for event in _event_rows(db, run):
            data.events.append((label, event[1], event[2], event[6], event[9]))
    data.summary = list(rows.values())
    if isinstance(selection, PreparedStudy):
        _study(data, db, selection, rows)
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
            _study(data, db, matrix, rows)
    if comparison:
        _comparison(data, comparison, {key: i for i, key in enumerate(run_ids)})
    else:
        fingerprints = unit_evidence_fingerprints(db)
        data.about.append(
            (
                "Readings",
                "Run-relative hours, all qualities, overrides and canonical assay values.",
            )
        )
        for index, run in enumerate(scope.runs):
            data.add(_raw(db, run, index, fingerprints))
    return run_ids
