"""Detached bounded series preparation shared by run data, comparison and typed queries."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Sequence
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.authorization import scope_workspace_query
from app.core.ph_calibration import outside_calibrated_span, ph_span
from app.core.quality import MeasurementQuality
from app.models.domain import (
    DataSource,
    MeasurementChannel,
    MetricMapping,
    ProcessPhase,
    Run,
)
from app.schemas.auth import Principal
from app.schemas.data_revision import RunDataRevision
from app.schemas.ph_calibration import ReadingNotes
from app.schemas.runs import RunComparisonMissingReason
from app.schemas.series import (
    EventAlignment,
    EventAnchorResolution,
    EventOccurrence,
    SeriesDescriptor,
    SeriesFrame,
    SeriesGapReason,
    SeriesSummary,
    SeriesView,
    TerminalGapReason,
)
from app.services.audit_snapshots import (
    AnalysisWarningCode,
    JsonValue,
    analysis_warning_snapshot,
)
from app.services.channel_decimation import decimate_series
from app.services.channel_series import (
    ChannelQualityExclusion,
    ChannelSeriesRead,
    read_channel_series,
)
from app.services.channel_summaries import summarize_channel_points
from app.services.comparison_at_time import ComparisonAtTimes
from app.services.event_anchors import (
    resolve_event_anchor_alignment_inputs,
    resolve_event_kind_alignment,
)
from app.services.scientific_catalog import (
    read_catalog_epoch,
    scientific_catalog_fingerprint,
)

logger = logging.getLogger(__name__)

SERIES_REDUCTION_ALGORITHM = "minmax"
SERIES_REDUCTION_VERSION = 1

SeriesAlignment = Literal["relative", "absolute"]
_SeriesKey = tuple[str, UUID, UUID, int | None, UUID | None, str | None]


@dataclass(frozen=True)
class SeriesSelection:
    """One normalized bounded read of native series in a single coordinate frame."""

    run_ids: tuple[str, ...]
    qualities: tuple[MeasurementQuality, ...]
    point_budget: int
    metric_codes: tuple[str, ...] | None = None
    # Present the metrics in the order `metric_codes` names them. Off by default: the run-data
    # endpoint's selector is a filter that may not reorder its variables
    # (docs/contracts/run-data.md), while a series query is a reader's chosen plotting order.
    order_by_requested_metrics: bool = False
    acquisition_ids: tuple[UUID, ...] | None = None
    alignment: SeriesAlignment = "relative"
    event_anchor: str | None = None
    event_anchor_kind: str | None = None
    occurrence: EventOccurrence = "first"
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
    source_unit_ids: frozenset[UUID]
    observation_origins: tuple[dict[str, str | int], ...]
    times: tuple[float, ...]
    source_time_hours: tuple[float, ...]
    timestamps: tuple[datetime | None, ...]
    values: tuple[float, ...]
    qualities: tuple[MeasurementQuality, ...]
    summary: SeriesSummary | None
    reading_notes: ReadingNotes
    gap_after: tuple[bool, ...]
    gap_reasons: tuple[SeriesGapReason | None, ...]
    terminal_gap_reason: TerminalGapReason | None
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
    detail: Mapping[str, JsonValue]


@dataclass(frozen=True)
class PreparedSeriesRead:
    """Closed detached result of one bounded series preparation."""

    selection: SeriesSelection
    catalog_fingerprint: str
    catalogue_epoch: int
    input_revisions: tuple[RunDataRevision, ...]
    event_alignment: EventAlignment | None
    growth_anchor_metrics: tuple[str, ...]
    runs: tuple[PreparedRunContext, ...]
    series: tuple[PreparedSeries, ...]
    missing_series: tuple[PreparedMissingSeries, ...]
    metrics: tuple[PreparedSeriesMetric, ...]
    diagnostics: tuple[SeriesDiagnostic, ...]
    quality_exclusions: tuple[dict[str, SeriesDescriptor | str | int | None], ...]
    eligibility_exclusions: tuple[dict[str, UUID | str | int | None], ...]
    discovered_series_count: int
    runs_with_observations: frozenset[str]
    hydrated_measurement_count: int
    reduction_algorithm: Literal["minmax"] = SERIES_REDUCTION_ALGORITHM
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


def _series_sort_key(key: _SeriesKey) -> tuple[tuple[bool, UUID | int | str | None], ...]:
    """Order native series by their own identity types, so version 2 precedes version 10."""
    return tuple((value is None, value) for value in key[1:])


def resolve_series_scope(
    db: Session,
    actor: Principal,
    run_ids: Sequence[str],
    *,
    missing_code: str,
) -> SeriesScope:
    """Resolve every requested run in one snapshot, or refuse the whole selection."""
    runs = (
        scope_workspace_query(db.query(Run), Run.workspace_id, actor)
        .filter(Run.id.in_(run_ids))
        .all()
    )
    found = {str(run.id): run for run in runs}
    missing_run_ids = [run_id for run_id in run_ids if run_id not in found]
    if missing_run_ids:
        raise HTTPException(status_code=404, detail={"code": missing_code})
    return SeriesScope(
        runs=tuple(found[run_id] for run_id in run_ids),
        catalog_fingerprint=scientific_catalog_fingerprint(db),
        catalogue_epoch=read_catalog_epoch(db),
    )


def _quality_exclusion_payload(
    exclusion: ChannelQualityExclusion, catalog_fingerprint: str, view: SeriesView
) -> dict[str, SeriesDescriptor | str | int | None]:
    """Attach the consumed snapshot identity to one quality-excluded native series."""
    identity = exclusion.identity
    return {
        "descriptor": identity.descriptor(catalog_fingerprint, view),
        "run_id": identity.run_id,
        "variable_name": identity.variable_name,
        "unit": identity.unit,
        "quality": exclusion.quality,
        "count": exclusion.count,
    }


def no_curated_measurement_diagnostics(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str],
    runs_with_points: set[str],
) -> list[SeriesDiagnostic]:
    """Report every selected run that holds no curated measurements at all.

    Counts the points of the run's channel rows, not the filtered result, so "never
    ingested" and "filters dropped every point" stay distinguishable.
    """
    candidates = [run_id for run_id in run_ids if run_id not in runs_with_points]
    if not candidates:
        return []

    curated_counts = {
        str(run_id): count
        for run_id, count in scope_workspace_query(
            db.query(MeasurementChannel.run_id, func.sum(MeasurementChannel.point_count)),
            MeasurementChannel.workspace_id,
            actor,
        )
        .filter(MeasurementChannel.run_id.in_(candidates))
        .group_by(MeasurementChannel.run_id)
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
            MetricMapping.ignore_reason.is_(None),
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
    anchors: Sequence[EventAnchorResolution],
    diagnostics: list[SeriesDiagnostic],
) -> dict[str, EventAnchorResolution]:
    by_run: dict[str, EventAnchorResolution] = {}
    for anchor in anchors:
        run_id = str(anchor.run_id)
        if anchor.status == "found":
            by_run[run_id] = anchor
            continue
        diagnostics.append(
            _diagnostic(
                AnalysisWarningCode.MISSING_ANCHOR,
                f"Run '{anchor.run_id}' is missing event anchor '{anchor.event_type}'.",
                run_id=run_id,
                event_anchor=anchor.event_type,
                status=anchor.status,
                event_id=str(anchor.event_id) if anchor.event_id is not None else None,
            )
        )
    return by_run


def _phase_diagnostics(
    db: Session,
    selection: SeriesSelection,
    diagnostics: list[SeriesDiagnostic],
) -> None:
    if selection.phase_filter is None:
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


def _non_numeric_diagnostics(
    result: ChannelSeriesRead, run_index: dict[str, int]
) -> list[SeriesDiagnostic]:
    """Report every selected observation that holds no number to plot."""
    counts: dict[tuple[str, str], int] = {}
    for item in result.series:
        if item.non_numeric_count:
            key = (item.identity.run_id, item.identity.variable_name)
            counts[key] = counts.get(key, 0) + item.non_numeric_count
    diagnostics = []
    for (run_id, variable_name), count in sorted(
        counts.items(),
        key=lambda item: (run_index.get(item[0][0], len(run_index)), item[0][1]),
    ):
        logger.warning(
            "Skipping measurement rows with non-numeric values",
            extra={"run_id": run_id, "variable_name": variable_name, "row_count": count},
        )
        diagnostics.append(
            _diagnostic(
                AnalysisWarningCode.NON_NUMERIC_SKIPPED,
                f"Skipped {count} measurement row(s) for '{variable_name}' without numeric values.",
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
        if selection.requested_unit is not None and (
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
    *,
    include_summary: bool = False,
    at_times: ComparisonAtTimes | None = None,
    growth_metric_codes: frozenset[str] = frozenset(),
) -> PreparedSeriesRead:
    """Prepare every discovered native series of one snapshot in one coordinate frame.

    The caller owns the read-only scientific snapshot. Every returned identity, count and
    reason is detached, so the transaction can close before the response is serialized.
    """
    runs_by_id = scope.runs_by_id
    run_index = {run_id: index for index, run_id in enumerate(selection.run_ids)}
    diagnostics: list[SeriesDiagnostic] = []
    kind = selection.event_anchor_kind
    event_alignment = None
    if kind is not None:
        event_alignment = resolve_event_kind_alignment(
            db, selection.run_ids, kind, selection.occurrence
        )
    elif selection.event_anchor is not None:
        event_alignment = EventAlignment(
            rule="earliest_timed_event",
            anchors=resolve_event_anchor_alignment_inputs(
                db, selection.run_ids, selection.event_anchor
            ),
        )
    _phase_diagnostics(db, selection, diagnostics)
    metric_codes = selection.metric_codes
    if at_times is not None and metric_codes is not None:
        metric_codes = tuple(sorted(set(metric_codes) | at_times.metric_codes))

    result = read_channel_series(
        db,
        actor,
        run_ids=list(selection.run_ids),
        metric_codes=list(metric_codes) if metric_codes is not None else None,
        acquisition_ids=list(selection.acquisition_ids)
        if selection.acquisition_ids is not None
        else None,
        qualities=list(selection.qualities),
        start_hours=selection.start_hours,
        end_hours=selection.end_hours,
        phase_type=selection.phase_filter,
    )
    growth_anchor_metrics = tuple(
        sorted(
            growth_metric_codes.intersection(
                selection.metric_codes
                if selection.metric_codes is not None
                else (item.identity.variable_name for item in result.series if item.plottable_count)
            )
        )
    )
    if growth_anchor_metrics:
        kind = "inoculation"
        event_alignment = resolve_event_kind_alignment(
            db, selection.run_ids, kind, selection.occurrence
        )
    selector = kind or selection.event_anchor
    timed_anchors = _anchor_alignment(
        event_alignment.anchors if event_alignment else (), diagnostics
    )
    anchored = event_alignment is not None and selection.alignment != "absolute"
    if at_times is not None:
        at_times.read_channels(
            result,
            {
                run_id: anchor.event_ts_utc
                for run_id, anchor in timed_anchors.items()
                if anchor.event_ts_utc is not None
            },
            anchored=anchored,
            absolute=selection.alignment == "absolute",
        )
        if selection.metric_codes is not None:
            result = result.for_metrics(selection.metric_codes)

    metric_units: dict[str, set[str]] = {}
    metric_methods: dict[str, set[str]] = {}
    metric_bases: dict[str, set[str]] = {}
    metric_run_ids: dict[str, set[str]] = {}
    for item in result.series:
        if not item.plottable_count:
            continue
        identity = item.identity
        metric_run_ids.setdefault(identity.variable_name, set()).add(identity.run_id)
        if identity.unit is not None:
            metric_units.setdefault(identity.variable_name, set()).add(identity.unit)
        if identity.method is not None:
            metric_methods.setdefault(identity.variable_name, set()).add(identity.method)
        if identity.basis is not None:
            metric_bases.setdefault(identity.variable_name, set()).add(identity.basis)

    plotted = [item for item in result.series if item.points.plottable.any()]
    metric_display_names: dict[str, str] = {}
    for item in plotted:
        metric_display_names.setdefault(item.identity.variable_name, item.variable_display_name)

    diagnostics.extend(_non_numeric_diagnostics(result, run_index))
    diagnostics.extend(
        _compatibility_diagnostics(
            selection, metric_display_names, metric_units, metric_methods, metric_bases
        )
    )

    if not anchored:
        timed_anchors = {}
    views = {
        run_id: SeriesView(
            frame="absolute"
            if selection.alignment == "absolute"
            else ("anchor_relative" if run_id in timed_anchors else "run_relative"),
            run_origin_ts_utc=run.origin_ts_utc,
            run_origin_kind=run.origin_kind,
            anchor_event_id=timed_anchors[run_id].event_id if run_id in timed_anchors else None,
            anchor_event_type=selector if run_id in timed_anchors else None,
            anchor_ts_utc=timed_anchors[run_id].event_ts_utc if run_id in timed_anchors else None,
        )
        for run_id, run in runs_by_id.items()
    }

    discovered = {item.identity.key: item.identity for item in result.series}
    ineligible_keys = {item.identity.key for item in result.series if not item.eligible}
    for exclusion in result.quality_exclusions:
        discovered[exclusion.identity.key] = exclusion.identity
        ineligible_keys.discard(exclusion.identity.key)

    if at_times is not None:
        at_times.read_assays(
            db,
            {
                run_id: view
                for run_id, view in views.items()
                if not anchored or view.anchor_ts_utc is not None
            },
            selection.qualities,
            selection.phase_filter,
        )

    series: list[PreparedSeries] = []
    excluded_series: dict[_SeriesKey, RunComparisonMissingReason] = {}
    # A series query that names its metrics gets them back in that order: a saved comparison is
    # drawn in the order the reader chose, not in alphabetical order of the stored codes.
    metric_order = (
        {code: index for index, code in enumerate(selection.metric_codes or ())}
        if selection.order_by_requested_metrics
        else {}
    )
    for item in sorted(
        plotted,
        key=lambda item: (
            run_index[item.identity.run_id],
            metric_order.get(item.identity.variable_name, len(metric_order)),
            item.identity.variable_name,
            _series_sort_key(item.identity.key),
        ),
    ):
        identity = item.identity
        key = identity.key
        run_id = identity.run_id
        variable_name = identity.variable_name
        points = item.points
        anchor_ts = views[run_id].anchor_ts_utc
        if anchored and anchor_ts is None:
            excluded_series[key] = "missing_anchor"
            continue
        missing_instant_count = (
            points.missing_instant_count
            if anchor_ts is not None or selection.alignment == "absolute"
            else 0
        )
        if missing_instant_count:
            # Every anchored point comes from a persisted ts_utc. Deriving one here from a
            # run origin would place exactly the rows the ingestion pipeline refused to
            # place, against a relation nothing enforces.
            excluded_series[key] = "missing_absolute_timestamps"
            diagnostics.append(
                _diagnostic(
                    AnalysisWarningCode.MISSING_ABSOLUTE_TIMESTAMPS,
                    f"Series '{variable_name}' for run '{run_id}' is excluded from "
                    f"'{selector or selection.alignment}' alignment: "
                    f"{missing_instant_count} point(s) "
                    "have no ts_utc. Declaring a run origin persists one for the run's "
                    "relative-frame rows.",
                    run_id=run_id,
                    variable_name=variable_name,
                    event_anchor=selector,
                    missing_point_count=missing_instant_count,
                    acquisition_id=str(identity.acquisition.id),
                )
            )
            continue
        summary = summarize_channel_points(points) if include_summary else None
        decimated = decimate_series(
            points.time_hours,
            points.value,
            selection.point_budget,
            unavailable=points.unavailable,
        )
        retained = [points.point(int(position)) for position in decimated.indices]
        aligned = [point.view_hours(anchor_ts) for point in retained]
        order = sorted(range(len(retained)), key=aligned.__getitem__)
        frame: SeriesFrame = (
            "absolute"
            if selection.alignment == "absolute"
            else "anchor_relative"
            if anchor_ts is not None
            else "run_relative"
        )
        span = ph_span(variable_name, runs_by_id[run_id].ph_calibration_buffers)
        reading_notes = (
            {
                position: [note]
                for position, at in enumerate(order)
                if not retained[at].unavailable
                if (note := outside_calibrated_span(retained[at].value, span)) is not None
            }
            if span is not None
            else {}
        )
        series.append(
            PreparedSeries(
                descriptor=identity.descriptor(scope.catalog_fingerprint, views[run_id]),
                run_id=run_id,
                variable_name=variable_name,
                variable_display_name=item.variable_display_name,
                unit=identity.unit,
                source_unit_ids=frozenset(
                    source.source_unit_id
                    for source in points.sources
                    if source.source_unit_id is not None
                ),
                observation_origins=tuple(retained[at].observation_origin for at in order),
                times=tuple(aligned[at] for at in order),
                source_time_hours=tuple(retained[at].time_hours for at in order),
                timestamps=tuple(retained[at].ts_utc for at in order),
                values=tuple(retained[at].value for at in order),
                qualities=tuple(retained[at].quality for at in order),
                summary=summary,
                reading_notes=reading_notes,
                gap_after=tuple(bool(decimated.gap_after[at]) for at in order),
                gap_reasons=tuple(decimated.gap_reasons[at] for at in order),
                terminal_gap_reason=decimated.terminal_gap_reason
                if order[-1] == len(retained) - 1
                else None,
                median_interval_hours=decimated.median_interval_hours,
                original_point_count=decimated.original_point_count,
                frame=frame,
                anchor_event_type=views[run_id].anchor_event_type,
            )
        )
        if decimated.original_point_count > len(retained):
            diagnostics.append(
                _diagnostic(
                    AnalysisWarningCode.SERIES_DOWNSAMPLED,
                    f"Series '{variable_name}' for run '{run_id}' was "
                    f"downsampled from {decimated.original_point_count} to "
                    f"{len(retained)} points.",
                    run_id=run_id,
                    variable_name=variable_name,
                    point_count=len(retained),
                    original_point_count=decimated.original_point_count,
                )
            )

    metric_names = (
        list(selection.metric_codes)
        if selection.metric_codes is not None
        else sorted(
            {
                *metric_display_names,
                *(item.identity.variable_name for item in result.series),
            }
        )
    )
    returned_keys = {item.identity.key for item in plotted} - set(excluded_series)
    missing_series = [
        PreparedMissingSeries(
            run_id=identity.run_id,
            variable_name=identity.variable_name,
            descriptor=identity.descriptor(scope.catalog_fingerprint, views[identity.run_id]),
            reason=excluded_series.get(
                key,
                "ineligible_observations" if key in ineligible_keys else "no_numeric_measurements",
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
        event_alignment=event_alignment if anchored else None,
        growth_anchor_metrics=growth_anchor_metrics,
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
            _quality_exclusion_payload(item, scope.catalog_fingerprint, views[item.identity.run_id])
            for item in result.quality_exclusions
        ),
        eligibility_exclusions=tuple(result.eligibility_exclusions),
        discovered_series_count=len(discovered),
        runs_with_observations=frozenset(item.identity.run_id for item in plotted),
        hydrated_measurement_count=sum(len(item.points) for item in result.series),
    )
