"""Prepare independent assay results in the comparison's per-run coordinate views."""

from array import array
from dataclasses import dataclass, field, replace
from datetime import datetime
from math import isfinite
from typing import cast
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.elapsed import elapsed_hours
from app.core.quality import DEFAULT_QUALITY_FILTER, MeasurementQuality, validate_quality_value
from app.models.domain import Acquisition, AssayResult, DataSource, IngestionJob, Sample, Unit
from app.schemas.series import SeriesDescriptor, SeriesSummary
from app.services.audit_snapshots import AnalysisWarningCode
from app.services.channel_decimation import decimate_series
from app.services.channel_summaries import summarize_readings
from app.services.comparison_treatments import ComparisonTraces, TreatmentAssayReadings
from app.services.run_companions import (
    AssayDescriptors,
    assay_eligibility_rows,
    assay_quality_rows,
    assay_selection,
    sample_in_phase,
)
from app.services.run_frame_hours import place_sample
from app.services.scientific_eligibility import RESULT_CENSORED
from app.services.series_diagnostics import (
    COMPATIBILITY_CODES,
    SeriesDiagnostic,
    compatibility_diagnostics,
    series_diagnostic,
)
from app.services.series_queries import (
    PreparedMissingSeries,
    PreparedSeriesMetric,
    PreparedSeriesRead,
)

type _AssayKey = tuple[str, str, UUID, int | None, UUID | None, str | None]


@dataclass(frozen=True, slots=True)
class AssayPoint:
    """One placed canonical assay value with its stored sample and result identities."""

    sample_id: UUID
    sample_code: str
    sample_name: str | None
    origin: dict[str, str | int]
    time: float | None
    source_hours: float | None
    run_hours: float | None
    timestamp: datetime | None
    value: float
    quality: MeasurementQuality


@dataclass(frozen=True, slots=True)
class PreparedAssaySeries:
    """One assay acquisition and metric with reduced, aligned observations."""

    descriptor: SeriesDescriptor
    run_id: str
    variable_name: str
    variable_display_name: str
    points: tuple[AssayPoint, ...]
    summary: SeriesSummary | None
    median_interval_hours: float | None
    original_point_count: int


def _assay_summary(
    times: NDArray[np.float64],
    values: NDArray[np.float64],
    run_hours: NDArray[np.float64],
    usable: NDArray[np.bool_],
) -> SeriesSummary | None:
    summary_hours = times if (np.isnan(run_hours) & np.isfinite(values)).any() else run_hours
    return summarize_readings(summary_hours[usable], values[usable])


@dataclass(slots=True)
class _AssayGroup:
    descriptor: SeriesDescriptor
    run_id: str
    code: str
    name: str
    points: list[AssayPoint] = field(default_factory=list)
    non_numeric_count: int = 0
    last_missing: float = -np.inf
    last_measured: float = -np.inf
    missing_point_count: int = 0
    treatment_readings: TreatmentAssayReadings | None = None
    retain_points: bool = True
    placed_count: int = 0
    summary_run_hours: array[float] = field(default_factory=lambda: array("d"))
    summary_usable: bytearray = field(default_factory=bytearray)

    def add(self, result: AssayResult, sample: Sample, *, available: bool) -> None:
        value = result.canonical_value_numeric if available and result.censoring is None else None
        numeric = value is not None and isfinite(value)
        if not numeric:
            self.non_numeric_count += int(available)
        source_hours, hours, instant, time, missing = place_sample(
            sample.sample_time_hours, sample.sample_ts_utc, self.descriptor.view
        )
        if missing is not None:
            self.missing_point_count += int(numeric)
            return
        sample_at = (
            cast(datetime, instant).timestamp()
            if self.descriptor.view.frame == "absolute"
            else time
        )
        if available and sample_at is not None and result.quality in DEFAULT_QUALITY_FILTER:
            if numeric:
                self.last_measured = max(self.last_measured, sample_at)
            else:
                self.last_missing = max(self.last_missing, sample_at)
        if self.treatment_readings is not None and time is not None and isfinite(time):
            self.treatment_readings.append(time, value if numeric else None)
            if not self.retain_points:
                self.summary_run_hours.append(hours if hours is not None else np.nan)
                self.summary_usable.append(numeric and result.quality in DEFAULT_QUALITY_FILTER)
        if not numeric or value is None:
            return
        self.placed_count += 1
        if not self.retain_points:
            return
        origin = result.observation_origin
        assert origin is not None
        self.points.append(
            AssayPoint(
                sample.id,
                sample.sample_code,
                sample.sample_name,
                origin,
                time,
                source_hours,
                hours,
                instant,
                value,
                validate_quality_value(result.quality),
            )
        )

    def _endpoint(self, summary: SeriesSummary | None) -> SeriesSummary | None:
        if summary and self.last_missing > self.last_measured:
            return summary.model_copy(update={"last": None})
        return summary

    def _reduce(self, budget: int) -> PreparedAssaySeries:
        points = self.points
        if self.descriptor.view.frame == "absolute":
            points.sort(key=lambda point: (cast(datetime, point.timestamp), point.sample_id))
            zero = cast(datetime, points[0].timestamp)
            x = np.array([elapsed_hours(cast(datetime, point.timestamp), zero) for point in points])
        else:
            points.sort(key=lambda point: (cast(float, point.time), point.sample_id))
            x = np.array([point.time for point in points], dtype=np.float64)
        values = np.array([point.value for point in points])
        usable = np.array([point.quality in DEFAULT_QUALITY_FILTER for point in points])
        native_hours = np.array([point.run_hours for point in points], dtype=np.float64)
        summary = self._endpoint(_assay_summary(x, values, native_hours, usable))
        if summary and (np.isnan(native_hours) & np.isfinite(values)).any():
            frame = self.descriptor.view.frame
            if frame in {"absolute", "anchor_relative"}:
                summary = summary.model_copy(
                    update={"hours_basis": "first_sample" if frame == "absolute" else "anchor"}
                )
        reduction = decimate_series(x, values, budget)
        return PreparedAssaySeries(
            self.descriptor,
            self.run_id,
            self.code,
            self.name,
            tuple(points[index] for index in reduction.indices),
            summary,
            reduction.median_interval_hours,
            reduction.original_point_count,
        )

    def prepare(
        self,
        prepared: PreparedSeriesRead,
        diagnostics: list[SeriesDiagnostic],
    ) -> PreparedAssaySeries | PreparedMissingSeries | None:
        detail = dict(
            run_id=self.run_id,
            variable_name=self.code,
            acquisition_id=str(self.descriptor.acquisition.id),
        )
        label = f"Assay series '{self.code}' for run '{self.run_id}'"
        if self.non_numeric_count:
            diagnostics.append(
                series_diagnostic(
                    AnalysisWarningCode.NON_NUMERIC_SKIPPED,
                    f"Skipped {self.non_numeric_count} assay result(s) for '{self.code}' "
                    "without numeric canonical values."
                    + (
                        " The last sample has no measured value."
                        if self.last_missing > self.last_measured
                        else ""
                    ),
                    **detail,
                )
            )
        if not self.placed_count and not self.missing_point_count:
            return PreparedMissingSeries(
                self.run_id, self.code, self.descriptor, "no_numeric_measurements"
            )
        view = self.descriptor.view
        if prepared.event_alignment is not None and view.anchor_ts_utc is None:
            return PreparedMissingSeries(self.run_id, self.code, self.descriptor, "missing_anchor")
        if self.missing_point_count:
            code = (
                AnalysisWarningCode.MISSING_RELATIVE_TIME
                if view.frame == "run_relative"
                else AnalysisWarningCode.MISSING_ABSOLUTE_TIMESTAMPS
            )
            reason = (
                "lack usable run hours"
                if view.frame == "run_relative"
                else "have neither a timestamp nor hours that can be placed on the run origin"
            )
            diagnostics.append(
                series_diagnostic(
                    code,
                    f"{label} is excluded because {self.missing_point_count} sample(s) {reason}.",
                    event_anchor=view.anchor_event_type,
                    missing_point_count=self.missing_point_count,
                    **detail,
                )
            )
            return PreparedMissingSeries(self.run_id, self.code, self.descriptor, code.value)
        if not self.retain_points:
            assert self.treatment_readings is not None
            times, values = self.treatment_readings.columns()
            self.treatment_readings.summary = self._endpoint(
                _assay_summary(
                    times,
                    values,
                    np.frombuffer(self.summary_run_hours, dtype=np.float64),
                    np.frombuffer(self.summary_usable, dtype=np.bool_),
                )
            )
            return None
        series = self._reduce(prepared.selection.point_budget)
        if self.treatment_readings is not None:
            self.treatment_readings.summary = series.summary
        if len(series.points) < series.original_point_count:
            diagnostics.append(
                series_diagnostic(
                    AnalysisWarningCode.SERIES_DOWNSAMPLED,
                    f"{label} was downsampled from {series.original_point_count} to "
                    f"{len(series.points)} points.",
                    point_count=len(series.points),
                    original_point_count=series.original_point_count,
                    **detail,
                )
            )
        return series


def with_comparison_assays(
    db: Session, prepared: PreparedSeriesRead, treatments: ComparisonTraces | None = None
) -> tuple[PreparedSeriesRead, tuple[PreparedAssaySeries, ...]]:
    """Read assay series from the comparison's workspace-checked runs and snapshot."""
    selection = prepared.selection
    views = {run.run_id: run.view for run in prepared.runs}
    query, projection, reason = assay_selection(
        db, list(views), metric_codes=selection.metric_codes
    )
    independent = query.filter(
        ~projection, or_(Acquisition.source_kind == "assay", AssayResult.acquisition_id.is_(None))
    )
    if selection.phase_filter is not None:
        independent = independent.filter(sample_in_phase(selection.phase_filter))
    eligibility_rows = assay_eligibility_rows(independent, reason)
    quality_rows = assay_quality_rows(independent, reason, selection.qualities)
    units = dict(db.query(Unit.id, Unit.symbol).tuples().all())
    descriptors = AssayDescriptors(units, prepared.catalog_rows_fingerprint, views)
    eligibility = tuple(dict(row._mapping, unit=units.get(row.unit_id)) for row in eligibility_rows)
    quality = list(prepared.quality_exclusions)
    missing_by_quality: dict[str, PreparedMissingSeries] = {}
    for (
        acquisition,
        metric,
        unit_id,
        method,
        version,
        result_quality,
        count,
        run_id,
    ) in quality_rows:
        descriptor = descriptors.descriptor(run_id, acquisition, metric, version, unit_id, method)
        quality.append(
            dict(
                descriptor=descriptor,
                run_id=str(run_id),
                variable_name=metric.code,
                unit=descriptor.unit_symbol,
                quality=result_quality,
                count=count,
            )
        )
        missing_by_quality[descriptor.series_id()] = PreparedMissingSeries(
            str(run_id), metric.code, descriptor, "no_numeric_measurements"
        )

    source = independent.filter(or_(reason.is_(None), reason == RESULT_CENSORED))
    if treatments is None:
        source = source.filter(AssayResult.quality.in_(selection.qualities))
    rows = source.add_columns(Acquisition, Sample).order_by(AssayResult.id).yield_per(1000)
    groups: dict[_AssayKey, _AssayGroup] = {}
    for result, metric, _, _, acquisition, sample in rows:
        unit_id = result.canonical_unit_id or metric.default_unit_id
        method = result.method if result.method is not None else metric.method
        version = result.measurement_type_version
        run_id = str(result.run_id)
        key = (run_id, metric.code, acquisition.id, version, unit_id, method)
        if key not in groups:
            descriptor = descriptors.descriptor(
                result.run_id, acquisition, metric, version, unit_id, method
            )
            groups[key] = _AssayGroup(
                descriptor,
                run_id,
                metric.code,
                metric.name,
                treatment_readings=None if treatments is None else TreatmentAssayReadings(),
                retain_points=treatments is None or treatments.include_members,
            )
        groups[key].add(
            result,
            sample,
            available=result.quality in selection.qualities,
        )

    metric_names = {
        metric.variable_name: metric.variable_display_name for metric in prepared.metrics
    }
    metric_units = {metric.variable_name: set(metric.units) for metric in prepared.metrics}
    metric_runs = {metric.variable_name: set(metric.run_ids) for metric in prepared.metrics}
    assay_series = []
    missing = []
    # Assays join the channels here, so compatibility is judged again over both. An excluded
    # assay series still lists its metric and unit, but is not compared.
    compared_names = dict(metric_names)
    compared_units = {code: set(units) for code, units in metric_units.items()}
    compared_methods = {metric.variable_name: set(metric.methods) for metric in prepared.metrics}
    compared_bases = {metric.variable_name: set(metric.bases) for metric in prepared.metrics}
    diagnostics = [item for item in prepared.diagnostics if item.code not in COMPATIBILITY_CODES]
    omitted = IngestionJob.step_details["assay_ingest"]["omitted_metrics"]
    for owner, codes in db.execute(
        select(DataSource.run_id, omitted)
        .join(IngestionJob, IngestionJob.data_source_id == DataSource.id)
        .where(
            DataSource.run_id.in_(list(views)),
            DataSource.removed_at.is_(None),
            IngestionJob.status == "completed",
            omitted.is_not(None),
        )
    ):
        for code in codes:
            if selection.metric_codes is None or code in selection.metric_codes:
                diagnostics.append(
                    series_diagnostic(
                        AnalysisWarningCode.IMPORT_GAP,
                        f"Some {code} samples were left out. "
                        "The last measured value may precede the final sample.",
                        run_id=str(owner),
                        variable_name=code,
                    )
                )
    run_index = {run_id: index for index, run_id in enumerate(views)}
    for group in sorted(
        groups.values(),
        key=lambda item: (run_index[item.run_id], item.code, item.descriptor.acquisition.id),
    ):
        if group.placed_count or group.missing_point_count:
            metric_names.setdefault(group.code, group.name)
            metric_runs.setdefault(group.code, set()).add(group.run_id)
            if group.descriptor.unit_symbol is not None:
                metric_units.setdefault(group.code, set()).add(group.descriptor.unit_symbol)
        missing_by_quality.pop(group.descriptor.series_id(), None)
        item = group.prepare(prepared, diagnostics)
        if not isinstance(item, PreparedMissingSeries):
            compared_names.setdefault(group.code, group.name)
            for compared, value in (
                (compared_units, group.descriptor.unit_symbol),
                (compared_methods, group.descriptor.method),
                (compared_bases, group.descriptor.basis),
            ):
                if value is not None:
                    compared.setdefault(group.code, set()).add(value)
        if treatments is not None:
            treatments.add_assay(
                group.code,
                group.descriptor,
                None if isinstance(item, PreparedMissingSeries) else group.treatment_readings,
            )
        if isinstance(item, PreparedMissingSeries):
            missing.append(item)
        elif item is not None:
            assay_series.append(item)
    diagnostics.extend(
        compatibility_diagnostics(
            selection.requested_unit,
            compared_names,
            compared_units,
            compared_methods,
            compared_bases,
        )
    )
    missing.extend(missing_by_quality.values())
    discovered = {(group.run_id, group.code) for group in groups.values()}
    discovered.update((item.run_id, item.variable_name) for item in missing)
    ineligible = {(str(row.run_id), row.variable_name) for row in eligibility_rows}
    for item in prepared.missing_series:
        pair = item.run_id, item.variable_name
        if item.descriptor is not None:
            missing.append(item)
        elif pair not in discovered:
            missing.append(
                replace(item, reason="ineligible_observations") if pair in ineligible else item
            )
    missing.sort(
        key=lambda item: (
            run_index[item.run_id],
            item.variable_name,
            str(item.descriptor.acquisition.id) if item.descriptor else "",
        )
    )
    return replace(
        prepared,
        metrics=tuple(
            PreparedSeriesMetric(
                code,
                name,
                tuple(sorted(metric_units.get(code, set()))),
                tuple(sorted(compared_methods.get(code, set()))),
                tuple(sorted(compared_bases.get(code, set()))),
                tuple(run_id for run_id in views if run_id in metric_runs[code]),
            )
            for code, name in sorted(metric_names.items())
        ),
        missing_series=tuple(missing),
        diagnostics=tuple(diagnostics),
        quality_exclusions=tuple(quality),
        eligibility_exclusions=prepared.eligibility_exclusions + eligibility,
    ), tuple(assay_series)
