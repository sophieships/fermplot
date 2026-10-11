"""Detached bounded series preparation shared by run data, comparison and typed queries."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Sequence
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, case, false, func, or_
from sqlalchemy.orm import Session

from app.core.auth import workspace_enforcement_enabled
from app.core.authorization import scope_workspace_query
from app.models.domain import (
    Acquisition,
    AssayResult,
    DataSource,
    Measurement,
    MeasurementType,
    MetricMapping,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    Unit,
)
from app.schemas.auth import Principal
from app.schemas.runs import (
    ProcessPhaseRead,
    RunComparisonMissingReason,
    RunDetail,
    RunEventSummary,
)
from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesFrame, SeriesView
from app.services.assay_reads import assay_result_query, assay_result_read, sample_read
from app.services.audit_snapshots import (
    AnalysisWarningCode,
    JsonValue,
    analysis_warning_snapshot,
)
from app.services.event_anchors import resolve_event_anchor_alignment_inputs
from app.services.retained_measurements import (
    RetainedMeasurementRow,
    RetainedSeriesIdentity,
    select_retained_measurements,
)
from app.services.run_data_revisions import RunDataRevision
from app.services.scientific_catalog import read_catalog_epoch, scientific_catalog_fingerprint
from app.services.scientific_eligibility import assay_ineligibility_reason

logger = logging.getLogger(__name__)

SERIES_REDUCTION_ALGORITHM = "minmax"
SERIES_REDUCTION_VERSION = 1
COMPANION_ROW_LIMIT = 5000

SeriesAlignment = Literal["relative", "absolute"]


@dataclass(frozen=True)
class SeriesSelection:
    """One normalized bounded read of native series in a single coordinate frame."""

    run_ids: tuple[str, ...]
    qualities: tuple[str, ...]
    point_budget: int
    metric_codes: tuple[str, ...] | None = None
    # Present the metrics in the order `metric_codes` names them. Off by default: the run-data
    # endpoint's selector is a filter that may not reorder its variables
    # (docs/contracts/run-data.md), while a series query is a reader's chosen plotting order.
    order_by_requested_metrics: bool = False
    acquisition_ids: tuple[UUID, ...] | None = None
    alignment: SeriesAlignment = "relative"
    event_anchor: str | None = None
    phase_filter: str | None = None
    requested_unit: str | None = None
    start_hours: float | None = None
    end_hours: float | None = None


@dataclass(frozen=True)
class SeriesScope:
    """Visible runs of one snapshot with the catalogue identity they were read under."""

    runs: tuple[Run, ...]
    catalog_fingerprint: str
    catalogue_epoch: int

    @property
    def runs_by_id(self) -> dict[str, Run]:
        """Index the requested runs by their canonical string identity."""
        return {str(run.id): run for run in self.runs}

    @property
    def input_revisions(self) -> tuple[RunDataRevision, ...]:
        """Report every consumed run revision in the requested order."""
        return tuple(
            RunDataRevision(run_id=run.id, data_revision=run.data_revision) for run in self.runs
        )


@dataclass(frozen=True)
class PreparedRunContext:
    """One consumed run and the exact coordinate view its series were read in."""

    run_id: str
    origin_ts_utc: datetime | None
    origin_kind: str | None
    view: SeriesView


@dataclass(frozen=True)
class PreparedSeries:
    """Sparse ordered observations of one native series with equal-length coordinates."""

    descriptor: SeriesDescriptor
    run_id: str
    variable_name: str
    variable_display_name: str
    unit: str | None
    observation_origins: tuple[dict, ...]
    times: tuple[float, ...]
    timestamps: tuple[datetime | None, ...]
    values: tuple[float, ...]
    qualities: tuple[str, ...]
    gap_after: tuple[bool, ...]
    median_interval_hours: float | None
    original_point_count: int
    frame: SeriesFrame
    anchor_event_type: str | None

    @property
    def retained_point_count(self) -> int:
        """Count the observations this response actually carries."""
        return len(self.times)

    @property
    def excluded_point_count(self) -> int:
        """Count the eligible observations the point budget left out."""
        return self.original_point_count - len(self.times)


@dataclass(frozen=True)
class PreparedMissingSeries:
    """One discovered or requested run/metric pair the response does not plot, and why."""

    run_id: str
    variable_name: str
    descriptor: SeriesDescriptor | None
    reason: RunComparisonMissingReason


@dataclass(frozen=True)
class PreparedSeriesMetric:
    """One metric present in at least one prepared run, with its consumed units."""

    variable_name: str
    variable_display_name: str
    units: tuple[str, ...]
    run_ids: tuple[str, ...]


@dataclass(frozen=True)
class SeriesDiagnostic:
    """One structured selection or compatibility fact about the prepared series."""

    code: str
    message: str
    detail: dict


@dataclass(frozen=True)
class PreparedSeriesRead:
    """Closed detached result of one bounded series preparation."""

    selection: SeriesSelection
    catalog_fingerprint: str
    catalogue_epoch: int
    input_revisions: tuple[RunDataRevision, ...]
    runs: tuple[PreparedRunContext, ...]
    series: tuple[PreparedSeries, ...]
    missing_series: tuple[PreparedMissingSeries, ...]
    metrics: tuple[PreparedSeriesMetric, ...]
    diagnostics: tuple[SeriesDiagnostic, ...]
    quality_exclusions: tuple[dict, ...]
    eligibility_exclusions: tuple[dict, ...]
    discovered_series_count: int
    runs_with_observations: frozenset[str]
    hydrated_measurement_count: int
    reduction_algorithm: str = SERIES_REDUCTION_ALGORITHM
    reduction_version: int = SERIES_REDUCTION_VERSION

    @property
    def original_point_count(self) -> int:
        """Sum the eligible observations behind every returned series."""
        return sum(item.original_point_count for item in self.series)

    @property
    def retained_point_count(self) -> int:
        """Sum the observations this response carries across every series."""
        return sum(item.retained_point_count for item in self.series)

    @property
    def excluded_point_count(self) -> int:
        """Sum the eligible observations the point budget left out."""
        return self.original_point_count - self.retained_point_count


def _diagnostic(code: AnalysisWarningCode, message: str, **detail: JsonValue) -> SeriesDiagnostic:
    return SeriesDiagnostic(**analysis_warning_snapshot(code=code, message=message, detail=detail))


def _series_sort_key(key: tuple) -> tuple:
    """Order native series by their own identity types, so version 2 precedes version 10."""
    return tuple((value is None, value) for value in key[1:])


def _aligned_time_hours(row: RetainedMeasurementRow, anchor_ts: datetime | None) -> float:
    """Return one point's hours from the anchor, or its persisted run-relative hours."""
    if anchor_ts is None:
        return row.time_hours
    # No None guard: an anchored series holding a point without ts_utc is excluded before
    # it reaches here, and a fallback to run-relative hours would mix two frames.
    return (row.ts_utc - anchor_ts).total_seconds() / 3600


def run_detail_read(db: Session, run: Run) -> RunDetail:
    """Project one run's detail record, the shape the API and the export bundle both serve."""
    return RunDetail(
        catalog_fingerprint=scientific_catalog_fingerprint(db),
        id=str(run.id),
        name=run.name,
        description=run.description,
        status=run.status,
        data_revision=run.data_revision,
        timezone=run.timezone,
        origin_ts_utc=run.origin_ts_utc,
        origin_kind=run.origin_kind,
        run_start_ts_utc=run.run_start_ts_utc,
        run_end_ts_utc=run.run_end_ts_utc,
        metadata=run.run_metadata,
        experiment_id=str(run.experiment_id) if run.experiment_id else None,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def run_event_summary(row: RunEvent) -> RunEventSummary:
    """Project one recorded run event without asserting an alignment transform."""
    return RunEventSummary(
        id=str(row.id),
        event_type=row.event_type,
        event_ts_utc=row.event_ts_utc,
        time_source=row.time_source,
        description=row.description,
        created_at=row.created_at,
        created_by=row.created_by,
    )


def process_phase_read(phase: ProcessPhase) -> ProcessPhaseRead:
    """Project one declared process phase and its explicit boundaries."""
    return ProcessPhaseRead(
        id=phase.id,
        run_id=phase.run_id,
        phase_type=phase.phase_type,
        start_event_id=phase.start_event_id,
        end_event_id=phase.end_event_id,
        start_ts_utc=phase.start_ts_utc,
        end_ts_utc=phase.end_ts_utc,
        start_time_hours=phase.start_time_hours,
        end_time_hours=phase.end_time_hours,
        description=phase.description,
        metadata=phase.phase_metadata,
        created_at=phase.created_at,
        updated_at=phase.updated_at,
    )


def resolve_series_scope(
    db: Session,
    actor: Principal,
    run_ids: Sequence[str],
    *,
    missing_code: str,
    legacy_detail: bool = False,
) -> SeriesScope:
    """Resolve every requested run in one snapshot, or refuse the whole selection.

    ``legacy_detail`` preserves the pre-enforcement comparison error body for the one
    caller that shipped it; every other caller stays generic in both modes.
    """
    runs = (
        scope_workspace_query(db.query(Run), Run.workspace_id, actor)
        .filter(Run.id.in_(run_ids))
        .all()
    )
    found = {str(run.id): run for run in runs}
    missing_run_ids = [run_id for run_id in run_ids if run_id not in found]
    if missing_run_ids:
        if legacy_detail and not workspace_enforcement_enabled():
            raise HTTPException(
                status_code=404,
                detail={"message": "Run not found", "run_ids": missing_run_ids},
            )
        raise HTTPException(status_code=404, detail={"code": missing_code})
    return SeriesScope(
        runs=tuple(found[run_id] for run_id in run_ids),
        catalog_fingerprint=scientific_catalog_fingerprint(db),
        catalogue_epoch=read_catalog_epoch(db),
    )


def read_cohort_events(db: Session, run_ids: Sequence[str]) -> dict[str, list[RunEventSummary]]:
    """Read cohort annotations in the same snapshot as the curves they overlay."""
    result: dict[str, list[RunEventSummary]] = {run_id: [] for run_id in run_ids}
    for row in (
        db.query(RunEvent)
        .filter(RunEvent.run_id.in_(run_ids))
        .order_by(RunEvent.event_ts_utc.asc().nullsfirst(), RunEvent.created_at, RunEvent.id)
        .all()
    ):
        result[str(row.run_id)].append(run_event_summary(row))
    return result


def read_cohort_phases(db: Session, run_ids: Sequence[str]) -> dict[str, list[ProcessPhaseRead]]:
    """Read declared phase boundaries in the same snapshot as the curves they overlay."""
    result: dict[str, list[ProcessPhaseRead]] = {run_id: [] for run_id in run_ids}
    for row in (
        db.query(ProcessPhase)
        .filter(ProcessPhase.run_id.in_(run_ids))
        .order_by(ProcessPhase.created_at, ProcessPhase.id)
        .all()
    ):
        result[str(row.run_id)].append(process_phase_read(row))
    return result


def _quality_exclusion_payload(
    exclusion: dict, catalog_fingerprint: str, view: SeriesView
) -> dict:
    """Attach the consumed snapshot identity to one quality-excluded native series."""
    return {
        "descriptor": exclusion["identity"].descriptor(catalog_fingerprint, view),
        "run_id": str(exclusion["run_id"]),
        "variable_name": exclusion["variable_name"],
        "unit": exclusion["unit"],
        "quality": exclusion["quality"],
        "count": exclusion["count"],
    }


def no_curated_measurement_diagnostics(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str],
    runs_with_points: set[str],
) -> list[SeriesDiagnostic]:
    """Report every selected run that holds no curated measurements at all.

    Counts curated rows, not the filtered result, so "never ingested" and "filters
    dropped every point" stay distinguishable.
    """
    candidates = [run_id for run_id in run_ids if run_id not in runs_with_points]
    if not candidates:
        return []

    curated_counts = {
        str(run_id): count
        for run_id, count in scope_workspace_query(
            db.query(Measurement.run_id, func.count(Measurement.id)),
            Measurement.workspace_id,
            actor,
        )
        .filter(Measurement.run_id.in_(candidates))
        .group_by(Measurement.run_id)
        .all()
    }
    empty_run_ids = [run_id for run_id in candidates if curated_counts.get(run_id, 0) == 0]
    if not empty_run_ids:
        return []

    unresolved_by_run = {
        str(run_id): count
        for run_id, count in db.query(DataSource.run_id, func.count(MetricMapping.id))
        .join(MetricMapping, MetricMapping.data_source_id == DataSource.id)
        .filter(
            DataSource.run_id.in_(empty_run_ids),
            MetricMapping.measurement_type_id.is_(None),
        )
        .group_by(DataSource.run_id)
        .all()
    }

    return [
        _diagnostic(
            AnalysisWarningCode.NO_CURATED_MEASUREMENTS,
            f"Run '{run_id}' has no curated measurements; its upload produced no mapped columns.",
            run_id=run_id,
            unresolved_mapping_count=unresolved_by_run.get(run_id, 0),
        )
        for run_id in empty_run_ids
    ]


def _anchor_alignment(
    db: Session,
    selection: SeriesSelection,
    diagnostics: list[SeriesDiagnostic],
) -> tuple[dict[str, datetime], dict[str, UUID]]:
    anchor_by_run: dict[str, datetime] = {}
    anchor_id_by_run: dict[str, UUID] = {}
    if not selection.event_anchor:
        return anchor_by_run, anchor_id_by_run
    for anchor in resolve_event_anchor_alignment_inputs(
        db, list(selection.run_ids), selection.event_anchor
    ):
        if anchor.status == "found" and anchor.event_ts_utc is not None:
            anchor_by_run[anchor.run_id] = anchor.event_ts_utc
            anchor_id_by_run[anchor.run_id] = UUID(str(anchor.event_id))
            continue
        diagnostics.append(
            _diagnostic(
                AnalysisWarningCode.MISSING_ANCHOR,
                f"Run '{anchor.run_id}' is missing event anchor '{anchor.event_type}'.",
                run_id=anchor.run_id,
                event_anchor=anchor.event_type,
                status=anchor.status,
                event_id=anchor.event_id,
            )
        )
    return anchor_by_run, anchor_id_by_run


def _phase_diagnostics(
    db: Session,
    selection: SeriesSelection,
    diagnostics: list[SeriesDiagnostic],
) -> None:
    if not selection.phase_filter:
        return
    covered = {
        str(phase.run_id)
        for phase in db.query(ProcessPhase)
        .filter(
            ProcessPhase.run_id.in_(selection.run_ids),
            ProcessPhase.phase_type == selection.phase_filter,
        )
        .all()
    }
    diagnostics.extend(
        _diagnostic(
            AnalysisWarningCode.MISSING_PHASE,
            f"Run '{run_id}' has no phase '{selection.phase_filter}'.",
            run_id=run_id,
            phase_filter=selection.phase_filter,
        )
        for run_id in selection.run_ids
        if run_id not in covered
    )


def _count_diagnostics(result, run_index: dict[str, int]) -> list[SeriesDiagnostic]:
    """Report every observation the selection discovered but could not plot."""
    legacy: dict[tuple[str, str], int] = {}
    missing_time: dict[tuple[str, str], int] = {}
    non_numeric: dict[tuple[str, str], int] = {}
    for metadata in result.series_metadata:
        key = (metadata.run_id, metadata.variable_name)
        if metadata.legacy_identity_count:
            legacy[key] = legacy.get(key, 0) + metadata.legacy_identity_count
        if metadata.missing_time_count:
            missing_time[key] = missing_time.get(key, 0) + metadata.missing_time_count
        if metadata.non_numeric_count:
            non_numeric[key] = non_numeric.get(key, 0) + metadata.non_numeric_count

    diagnostics = []
    for run_id, count in sorted(
        result.metadata_incomplete_counts.items(),
        key=lambda item: run_index.get(item[0], len(run_index)),
    ):
        logger.warning(
            "Skipping measurement rows with incomplete metadata",
            extra={"run_id": run_id, "row_count": count},
        )
        diagnostics.append(
            _diagnostic(
                AnalysisWarningCode.METADATA_INCOMPLETE,
                f"Skipped {count} measurement row(s) without variable metadata.",
                run_id=run_id,
            )
        )
    for code, log_message, message, counts in (
        (
            AnalysisWarningCode.LEGACY_METRIC_IDENTITY,
            "Withholding measurements without a joined metric identity",
            "Withheld {count} measurement row(s) for '{variable_name}' because "
            "MeasurementType could not be joined.",
            legacy,
        ),
        (
            AnalysisWarningCode.MISSING_RELATIVE_TIME,
            "Skipping measurement rows with missing relative time",
            "Skipped {count} measurement row(s) for '{variable_name}' without time_hours.",
            missing_time,
        ),
        (
            AnalysisWarningCode.NON_NUMERIC_SKIPPED,
            "Skipping measurement rows with non-numeric values",
            "Skipped {count} measurement row(s) for '{variable_name}' without numeric values.",
            non_numeric,
        ),
    ):
        for (run_id, variable_name), count in sorted(
            counts.items(),
            key=lambda item: (run_index.get(item[0][0], len(run_index)), item[0][1]),
        ):
            logger.warning(
                log_message,
                extra={
                    "run_id": run_id,
                    "variable_name": variable_name,
                    "row_count": count,
                },
            )
            diagnostics.append(
                _diagnostic(
                    code,
                    message.format(count=count, variable_name=variable_name),
                    run_id=run_id,
                    variable_name=variable_name,
                )
            )
    return diagnostics


def _compatibility_diagnostics(
    selection: SeriesSelection,
    display_names: dict[str, str],
    units: dict[str, set[str]],
    methods: dict[str, set[str]],
    bases: dict[str, set[str]],
) -> list[SeriesDiagnostic]:
    diagnostics: list[SeriesDiagnostic] = []
    for variable_name in sorted(display_names):
        metric_units = units.get(variable_name, set())
        if len(metric_units) > 1:
            diagnostics.append(
                _diagnostic(
                    AnalysisWarningCode.UNIT_MISMATCH,
                    f"Metric '{variable_name}' has multiple units; "
                    "values are returned without conversion.",
                    variable_name=variable_name,
                    units=sorted(metric_units),
                )
            )
        if selection.requested_unit and (
            not metric_units or selection.requested_unit not in metric_units
        ):
            diagnostics.append(
                _diagnostic(
                    AnalysisWarningCode.UNSAFE_CONVERSION,
                    f"Metric '{variable_name}' was requested as "
                    f"'{selection.requested_unit}' but conversion is not automatic.",
                    variable_name=variable_name,
                    requested_unit=selection.requested_unit,
                    units=sorted(metric_units),
                )
            )
    diagnostics.extend(
        _diagnostic(
            AnalysisWarningCode.METHOD_MISMATCH,
            f"Metric '{variable_name}' has multiple methods.",
            variable_name=variable_name,
            methods=sorted(values),
        )
        for variable_name, values in sorted(methods.items())
        if len(values) > 1
    )
    diagnostics.extend(
        _diagnostic(
            AnalysisWarningCode.BASIS_MISMATCH,
            f"Metric '{variable_name}' has multiple reporting bases.",
            variable_name=variable_name,
            bases=sorted(values),
        )
        for variable_name, values in sorted(bases.items())
        if len(values) > 1
    )
    return diagnostics


def prepare_series(
    db: Session,
    actor: Principal,
    scope: SeriesScope,
    selection: SeriesSelection,
) -> PreparedSeriesRead:
    """Prepare every discovered native series of one snapshot in one coordinate frame.

    The caller owns the read-only scientific snapshot. Every returned identity, count and
    reason is detached, so the transaction can close before the response is serialized.
    """
    runs_by_id = scope.runs_by_id
    run_index = {run_id: index for index, run_id in enumerate(selection.run_ids)}
    diagnostics: list[SeriesDiagnostic] = []
    anchor_by_run, anchor_id_by_run = _anchor_alignment(db, selection, diagnostics)
    _phase_diagnostics(db, selection, diagnostics)

    result = select_retained_measurements(
        db,
        actor,
        catalog_fingerprint=scope.catalog_fingerprint,
        run_ids=list(selection.run_ids),
        max_points=selection.point_budget,
        metric_codes=list(selection.metric_codes) if selection.metric_codes is not None else None,
        acquisition_ids=list(selection.acquisition_ids)
        if selection.acquisition_ids is not None
        else None,
        qualities=list(selection.qualities),
        start_hours=selection.start_hours,
        end_hours=selection.end_hours,
        phase_type=selection.phase_filter,
    )

    metric_units: dict[str, set[str]] = {}
    metric_methods: dict[str, set[str]] = {}
    metric_bases: dict[str, set[str]] = {}
    metric_run_ids: dict[str, set[str]] = {}
    for metadata in result.series_metadata:
        if not metadata.plottable_count:
            continue
        metric_run_ids.setdefault(metadata.variable_name, set()).add(metadata.run_id)
        if metadata.unit is not None:
            metric_units.setdefault(metadata.variable_name, set()).add(metadata.unit)
        if metadata.method is not None:
            metric_methods.setdefault(metadata.variable_name, set()).add(metadata.method)
        if metadata.basis is not None:
            metric_bases.setdefault(metadata.variable_name, set()).add(metadata.basis)

    grouped_rows: dict[tuple, list[RetainedMeasurementRow]] = {}
    metric_display_names: dict[str, str] = {}
    for row in result.rows:
        grouped_rows.setdefault(row.key, []).append(row)
        metric_display_names.setdefault(
            row.variable_name, row.variable_display_name or row.variable_name
        )

    diagnostics.extend(_count_diagnostics(result, run_index))
    diagnostics.extend(
        _compatibility_diagnostics(
            selection, metric_display_names, metric_units, metric_methods, metric_bases
        )
    )

    anchored = selection.event_anchor is not None and selection.alignment != "absolute"
    views = {
        run_id: SeriesView(
            frame="absolute"
            if selection.alignment == "absolute"
            else ("anchor_relative" if anchored and run_id in anchor_by_run else "run_relative"),
            run_origin_ts_utc=run.origin_ts_utc,
            run_origin_kind=run.origin_kind,
            anchor_event_id=anchor_id_by_run.get(run_id)
            if anchored and run_id in anchor_by_run
            else None,
            anchor_event_type=selection.event_anchor
            if anchored and run_id in anchor_by_run
            else None,
            anchor_ts_utc=anchor_by_run.get(run_id) if anchored else None,
        )
        for run_id, run in runs_by_id.items()
    }

    discovered: dict[tuple, RetainedSeriesIdentity] = {}
    for metadata in result.series_metadata:
        if metadata.acquisition is None or metadata.measurement_type_id is None:
            continue
        if metadata.key not in discovered or metadata.ineligibility_reason is None:
            discovered[metadata.key] = metadata
    for exclusion in result.quality_exclusions:
        identity = exclusion["identity"]
        discovered[identity.key] = identity

    series: list[PreparedSeries] = []
    excluded_series: dict[tuple, RunComparisonMissingReason] = {}
    # A series query that names its metrics gets them back in that order: a saved comparison is
    # drawn in the order the reader chose, not in alphabetical order of the stored codes.
    metric_order = (
        {code: index for index, code in enumerate(selection.metric_codes or ())}
        if selection.order_by_requested_metrics
        else {}
    )
    for key, variable_rows in sorted(
        grouped_rows.items(),
        key=lambda item: (
            run_index[item[0][0]],
            metric_order.get(item[1][0].variable_name, len(metric_order)),
            item[1][0].variable_name,
            _series_sort_key(item[0]),
        ),
    ):
        first_row = variable_rows[0]
        run_id = first_row.run_id
        variable_name = first_row.variable_name
        anchor_ts = anchor_by_run.get(run_id) if anchored else None
        if anchored and anchor_ts is None:
            excluded_series[key] = "missing_anchor"
            continue
        if (
            anchor_ts is not None or selection.alignment == "absolute"
        ) and first_row.missing_absolute_count:
            # Every anchored point comes from a persisted ts_utc. Deriving one here from a
            # run origin would place exactly the rows the ingestion pipeline refused to
            # place, against a relation nothing enforces.
            excluded_series[key] = "missing_absolute_timestamps"
            diagnostics.append(
                _diagnostic(
                    AnalysisWarningCode.MISSING_ABSOLUTE_TIMESTAMPS,
                    f"Series '{variable_name}' for run '{run_id}' is excluded from "
                    f"'{selection.event_anchor or selection.alignment}' alignment: "
                    f"{first_row.missing_absolute_count} point(s) "
                    "have no ts_utc. Declaring a run origin persists one for the run's "
                    "relative-frame rows.",
                    run_id=run_id,
                    variable_name=variable_name,
                    event_anchor=selection.event_anchor,
                    missing_point_count=first_row.missing_absolute_count,
                    acquisition_id=str(first_row.acquisition.id),
                )
            )
            continue
        ordered = sorted(
            ((_aligned_time_hours(row, anchor_ts), row) for row in variable_rows),
            key=lambda item: item[0],
        )
        frame: SeriesFrame = (
            "absolute"
            if selection.alignment == "absolute"
            else "anchor_relative"
            if anchor_ts is not None
            else "run_relative"
        )
        series.append(
            PreparedSeries(
                descriptor=first_row.descriptor(scope.catalog_fingerprint, views[run_id]),
                run_id=run_id,
                variable_name=variable_name,
                variable_display_name=first_row.variable_display_name or variable_name,
                unit=first_row.unit,
                observation_origins=tuple(row.observation_origin for _time, row in ordered),
                times=tuple(time_hours for time_hours, _row in ordered),
                timestamps=tuple(row.ts_utc for _time, row in ordered),
                values=tuple(row.value_numeric for _time, row in ordered),
                qualities=tuple(row.quality for _time, row in ordered),
                gap_after=tuple(row.gap_after for _time, row in ordered),
                median_interval_hours=first_row.median_interval_hours,
                original_point_count=first_row.original_point_count,
                frame=frame,
                anchor_event_type=selection.event_anchor if anchor_ts is not None else None,
            )
        )
        if first_row.original_point_count > len(variable_rows):
            diagnostics.append(
                _diagnostic(
                    AnalysisWarningCode.SERIES_DOWNSAMPLED,
                    f"Series '{variable_name}' for run '{run_id}' was "
                    f"downsampled from {first_row.original_point_count} to "
                    f"{len(variable_rows)} points.",
                    run_id=run_id,
                    variable_name=variable_name,
                    point_count=len(variable_rows),
                    original_point_count=first_row.original_point_count,
                )
            )

    metric_names = (
        list(selection.metric_codes)
        if selection.metric_codes is not None
        else sorted(
            {
                *metric_display_names,
                *(metadata.variable_name for metadata in result.series_metadata),
            }
        )
    )
    returned_keys = set(grouped_rows) - set(excluded_series)
    missing_series = [
        PreparedMissingSeries(
            run_id=identity.run_id,
            variable_name=identity.variable_name,
            descriptor=identity.descriptor(scope.catalog_fingerprint, views[identity.run_id]),
            reason=excluded_series.get(
                key,
                "ineligible_observations"
                if identity.ineligibility_reason
                else "no_numeric_measurements",
            ),
        )
        for key, identity in sorted(
            discovered.items(), key=lambda item: (item[0][0], _series_sort_key(item[0]))
        )
        if key not in returned_keys
    ]
    discovered_pairs = {
        (identity.run_id, identity.variable_name) for identity in discovered.values()
    }
    ineligible_pairs = {
        (str(item["run_id"]), item["variable_name"]) for item in result.eligibility_exclusions
    }
    missing_series.extend(
        PreparedMissingSeries(
            run_id=run_id,
            variable_name=variable_name,
            descriptor=None,
            reason="ineligible_observations"
            if (run_id, variable_name) in ineligible_pairs
            else "no_numeric_measurements",
        )
        for run_id in selection.run_ids
        for variable_name in metric_names
        if (run_id, variable_name) not in discovered_pairs
    )
    missing_series.sort(
        key=lambda item: (
            run_index[item.run_id],
            item.variable_name,
            str(item.descriptor.acquisition.id) if item.descriptor else "",
        )
    )

    return PreparedSeriesRead(
        selection=selection,
        catalog_fingerprint=scope.catalog_fingerprint,
        catalogue_epoch=scope.catalogue_epoch,
        input_revisions=scope.input_revisions,
        runs=tuple(
            PreparedRunContext(
                run_id=run_id,
                origin_ts_utc=runs_by_id[run_id].origin_ts_utc,
                origin_kind=runs_by_id[run_id].origin_kind,
                view=views[run_id],
            )
            for run_id in selection.run_ids
        ),
        series=tuple(series),
        missing_series=tuple(missing_series),
        metrics=tuple(
            PreparedSeriesMetric(
                variable_name=variable_name,
                variable_display_name=metric_display_names.get(variable_name, variable_name),
                units=tuple(sorted(metric_units.get(variable_name, set()))),
                run_ids=tuple(
                    sorted(
                        metric_run_ids.get(variable_name, set()),
                        key=lambda run_id: run_index.get(run_id, len(run_index)),
                    )
                ),
            )
            for variable_name in sorted(metric_display_names)
        ),
        diagnostics=tuple(diagnostics),
        quality_exclusions=tuple(
            _quality_exclusion_payload(
                item, scope.catalog_fingerprint, views[str(item["run_id"])]
            )
            for item in result.quality_exclusions
        ),
        eligibility_exclusions=tuple(result.eligibility_exclusions),
        discovered_series_count=len(discovered),
        runs_with_observations=frozenset(key[0] for key in grouped_rows),
        hydrated_measurement_count=result.hydrated_measurement_count,
    )


def read_run_companions(
    db: Session,
    run_id: UUID,
    *,
    run: Run,
    catalog_fingerprint: str,
    metric_codes: Sequence[str] | None,
    qualities: Sequence[str],
    start_hours: float | None,
    end_hours: float | None,
) -> dict:
    """Read independent assay observations and chart annotations in the same snapshot."""
    samples = db.query(Sample).filter(Sample.run_id == run_id)
    reason = case(
        (AssayResult.acquisition_id.is_(None), "acquisition_unresolved"),
        else_=assay_ineligibility_reason(AssayResult, catalogue_fingerprint=catalog_fingerprint),
    )
    projection = or_(
        AssayResult.measurement_id.isnot(None),
        and_(
            Acquisition.source_kind == "timeseries",
            AssayResult.observation_origin["kind"].astext == "source_cell",
        ),
    )
    assays = (
        assay_result_query(db)
        .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
        .join(Sample, Sample.id == AssayResult.sample_id)
        .filter(AssayResult.run_id == run_id)
    )
    if metric_codes is not None:
        assays = assays.filter(
            MeasurementType.code.in_([code for code in metric_codes if "\x00" not in code])
        )
    if start_hours is not None:
        assays = assays.filter(Sample.sample_time_hours >= start_hours)
    if end_hours is not None:
        assays = assays.filter(Sample.sample_time_hours <= end_hours)
    projected_count = assays.filter(projection).count()
    independent = assays.filter(~func.coalesce(projection, false()))
    effective_unit = func.coalesce(AssayResult.canonical_unit_id, MeasurementType.default_unit_id)
    method = func.coalesce(AssayResult.method, MeasurementType.method)
    exclusion_columns = (
        AssayResult.run_id,
        AssayResult.acquisition_id,
        AssayResult.measurement_type_id,
        MeasurementType.code.label("variable_name"),
        effective_unit.label("unit_id"),
        reason.label("ineligibility_reason"),
    )
    eligibility_exclusions = [
        dict(row._mapping)
        for row in independent.with_entities(
            *exclusion_columns,
            func.count().label("count"),
        )
        .filter(reason.isnot(None))
        .group_by(*exclusion_columns)
        .all()
    ]
    quality_groups = (
        independent.with_entities(
            Acquisition,
            MeasurementType,
            effective_unit.label("unit_id"),
            method.label("method"),
            AssayResult.measurement_type_version,
            AssayResult.quality,
            func.count().label("count"),
        )
        .filter(reason.is_(None), AssayResult.quality.not_in(qualities))
        .group_by(
            Acquisition.id,
            MeasurementType.id,
            effective_unit,
            method,
            AssayResult.measurement_type_version,
            AssayResult.quality,
        )
        .all()
    )
    admitted = independent.filter(reason.is_(None), AssayResult.quality.in_(qualities))
    assay_total = admitted.count()
    assay_rows = (
        admitted.add_columns(Acquisition).order_by(AssayResult.id).limit(COMPANION_ROW_LIMIT).all()
    )
    unit_ids = {row[1].default_unit_id for row in assay_rows}
    unit_ids.update(row.unit_id for row in quality_groups)
    unit_ids.update(row["unit_id"] for row in eligibility_exclusions)
    units = (
        dict(db.query(Unit.id, Unit.symbol).filter(Unit.id.in_(unit_ids - {None})).all())
        if unit_ids - {None}
        else {}
    )
    view = SeriesView(
        frame="run_relative", run_origin_ts_utc=run.origin_ts_utc, run_origin_kind=run.origin_kind
    )

    def descriptor(acquisition, metric, version, unit_id, effective_method):
        return SeriesDescriptor(
            acquisition=AcquisitionRead.model_validate(acquisition),
            metric_id=metric.id,
            metric_version=version,
            unit_id=unit_id,
            unit_symbol=units.get(unit_id),
            method=effective_method,
            basis=metric.basis,
            catalog_fingerprint=catalog_fingerprint,
            view=view,
        )

    assay_results = []
    for result, metric, unit, canonical_unit, acquisition in assay_rows:
        result_read = assay_result_read(result, metric, unit, canonical_unit)
        result_read.descriptor = descriptor(
            acquisition,
            metric,
            result.measurement_type_version,
            result.canonical_unit_id or metric.default_unit_id,
            result.method or metric.method,
        )
        assay_results.append(result_read)
    quality_exclusions = [
        {
            "descriptor": descriptor(acquisition, metric, version, unit_id, effective_method),
            "run_id": str(run_id),
            "variable_name": metric.code,
            "unit": units.get(unit_id),
            "quality": quality,
            "count": count,
        }
        for (
            acquisition,
            metric,
            unit_id,
            effective_method,
            version,
            quality,
            count,
        ) in quality_groups
    ]
    for exclusion in eligibility_exclusions:
        exclusion["unit"] = units.get(exclusion["unit_id"])
    return {
        "samples": [
            sample_read(row)
            for row in samples.order_by(Sample.id).limit(COMPANION_ROW_LIMIT).all()
        ],
        "assay_results": assay_results,
        "assay_projection_count": projected_count,
        "assay_eligibility_exclusions": eligibility_exclusions,
        "assay_quality_exclusions": quality_exclusions,
        "sample_total": samples.count(),
        "assay_result_total": assay_total,
        "events": read_cohort_events(db, [str(run_id)])[str(run_id)],
        "phases": read_cohort_phases(db, [str(run_id)])[str(run_id)],
    }
