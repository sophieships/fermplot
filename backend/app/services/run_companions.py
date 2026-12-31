"""Assay observations, samples and chart annotations that accompany one run's series."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import islice
from typing import NamedTuple, TypedDict, cast
from uuid import UUID

from sqlalchemy import ColumnElement, Row, func, or_, select
from sqlalchemy.orm import Query, Session, aliased

from app.core.assay_rows import Censoring
from app.core.quality import MeasurementQuality, validate_quality_value
from app.models.domain import (
    Acquisition,
    AssayResult,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    Unit,
)
from app.models.run_events import event_order
from app.schemas.runs import KindedRunEventSummary, ProcessPhaseRead, RunEventSummary
from app.schemas.samples import CanonicalStatus, EndpointReading, SampleRead
from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView
from app.services.assay_reads import (
    assay_projection,
    assay_result_query,
    canonical_status,
    sample_read,
)
from app.services.endpoint_readings import readings
from app.services.run_frame_hours import sample_run_hours
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import (
    REPORTABLE_REASONS,
    RESULT_CENSORED,
    assay_import_gap,
    run_assay_ineligibility_reason,
)

COMPANION_ROW_LIMIT = 5000


type _AssayQuery = Query[Row[AssayResult, MeasurementType, Unit | None, Unit | None]]


class AssaySelection(NamedTuple):
    """The selected assay population and its projection and eligibility expressions."""

    query: _AssayQuery
    projection: ColumnElement[bool]
    reason: ColumnElement[str | None]


class _RunCompanions(TypedDict):
    samples: list[SampleRead]
    endpoints: list[EndpointReading]
    endpoints_truncated: bool
    assay_projection_count: int
    assay_eligibility_exclusions: list[dict[str, object]]
    assay_quality_exclusions: list[dict[str, object]]
    sample_total: int
    assay_result_total: int
    assay_censored_total: int
    reported_assay_total: int
    events: list[KindedRunEventSummary]
    phases: list[ProcessPhaseRead]


@dataclass(frozen=True, slots=True)
class RunAssayPlotRecord:
    """A stored assay and the context needed to plot it."""

    assay: AssayResult
    descriptor: SeriesDescriptor
    metric_code: str
    metric_display_name: str
    canonical_status: CanonicalStatus
    unit_symbol: str | None
    display_only_reason: str | None = None


@dataclass(frozen=True, slots=True)
class RunAssayObservation:
    """An independent eligible assay result in its canonical unit on the run clock."""

    acquisition: AcquisitionRead
    metric_id: UUID
    metric_version: int | None
    unit_id: UUID | None
    unit: str | None
    method: str | None
    source_unit_id: UUID | None
    time_hours: float | None
    value: float | None
    quality: MeasurementQuality
    censoring: Censoring | None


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


def kinded_run_event_summary(row: RunEvent) -> KindedRunEventSummary:
    """Include the recorded kind on an event a chart draws or Compare aligns on."""
    return KindedRunEventSummary(
        **run_event_summary(row).model_dump(), event_kind=row.event_kind, source=row.import_source
    )


def read_cohort_events[EventRead: RunEventSummary](
    db: Session, run_ids: Sequence[str], project: Callable[[RunEvent], EventRead]
) -> dict[str, list[EventRead]]:
    """Read cohort annotations in the same snapshot as the curves they overlay."""
    result: dict[str, list[EventRead]] = {run_id: [] for run_id in run_ids}
    for row in (
        db.query(RunEvent)
        .filter(RunEvent.run_id.in_(run_ids))
        .order_by(RunEvent.event_ts_utc.asc().nullsfirst(), *event_order())
        .all()
    ):
        result[str(row.run_id)].append(project(row))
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


def assay_selection(
    db: Session,
    run_ids: Sequence[str | UUID],
    *,
    metric_codes: Sequence[str] | None,
    start_hours: float | None = None,
    end_hours: float | None = None,
) -> AssaySelection:
    """Select assays for workspace-checked runs within the requested metrics and hours."""
    reason = run_assay_ineligibility_reason(
        AssayResult, MeasurementType, unit_fingerprints=unit_evidence_fingerprints(db)
    )
    projection = assay_projection()
    assays = (
        assay_result_query(db)
        .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
        .join(Sample, Sample.id == AssayResult.sample_id)
        .filter(AssayResult.run_id.in_(run_ids))
    )
    if metric_codes is not None:
        assays = assays.filter(
            MeasurementType.code.in_([code for code in metric_codes if "\x00" not in code])
        )
    if start_hours is not None:
        assays = assays.filter(Sample.sample_time_hours >= start_hours)
    if end_hours is not None:
        assays = assays.filter(Sample.sample_time_hours <= end_hours)
    return AssaySelection(assays, projection, reason)


def sample_in_phase(phase_filter: str) -> ColumnElement[bool]:
    """Match a sample within a phase of the given type on every clock the phase bounds."""
    return (
        select(ProcessPhase.id)
        .where(
            ProcessPhase.run_id == AssayResult.run_id,
            ProcessPhase.phase_type == phase_filter,
            or_(
                ProcessPhase.start_time_hours.is_(None),
                Sample.sample_time_hours >= ProcessPhase.start_time_hours,
            ),
            or_(
                ProcessPhase.end_time_hours.is_(None),
                Sample.sample_time_hours <= ProcessPhase.end_time_hours,
            ),
            or_(
                ProcessPhase.start_ts_utc.is_(None),
                Sample.sample_ts_utc >= ProcessPhase.start_ts_utc,
            ),
            or_(
                ProcessPhase.end_ts_utc.is_(None),
                Sample.sample_ts_utc <= ProcessPhase.end_ts_utc,
            ),
        )
        .exists()
    )


def read_run_assay_observations(
    db: Session,
    run_id: UUID,
    *,
    origin: datetime | None,
) -> Iterable[RunAssayObservation]:
    """Read eligible assay points at every quality from a workspace-checked run."""
    assays, projection, reason = assay_selection(db, [run_id], metric_codes=None)
    effective_unit = aliased(Unit)
    rows = (
        assays.filter(
            ~projection, ~assay_import_gap(), reason.is_(None) | (reason == RESULT_CENSORED)
        )
        .outerjoin(
            effective_unit,
            effective_unit.id == _assay_effective_unit(),
        )
        .with_entities(
            Acquisition,
            AssayResult.measurement_type_id,
            AssayResult.measurement_type_version,
            effective_unit.id,
            effective_unit.symbol,
            AssayResult.method,
            AssayResult.censoring,
            AssayResult.unit_id,
            Sample.sample_time_hours,
            Sample.sample_ts_utc,
            AssayResult.canonical_value_numeric,
            AssayResult.quality,
        )
        .order_by(AssayResult.id)
        .yield_per(1000)
    )
    descriptors: dict[UUID, AcquisitionRead] = {}
    for (
        acquisition,
        metric_id,
        version,
        unit_id,
        unit,
        method,
        censoring,
        source_unit_id,
        hours,
        instant,
        value,
        quality,
    ) in rows:
        if acquisition.id not in descriptors:
            descriptors[acquisition.id] = AcquisitionRead.model_validate(acquisition)
        yield RunAssayObservation(
            acquisition=descriptors[acquisition.id],
            metric_id=metric_id,
            metric_version=version,
            unit_id=unit_id,
            unit=unit,
            method=method,
            censoring=censoring,
            source_unit_id=source_unit_id,
            time_hours=sample_run_hours(hours, instant, origin),
            value=value,
            quality=validate_quality_value(quality),
        )


def _assay_effective_unit() -> ColumnElement[UUID | None]:
    return cast(
        ColumnElement[UUID | None],
        func.coalesce(AssayResult.canonical_unit_id, MeasurementType.default_unit_id),
    )


def assay_eligibility_rows(
    independent: _AssayQuery,
    reason: ColumnElement[str | None],
) -> list[Row[UUID, UUID | None, UUID, str, UUID | None, str | None, int]]:
    """Count ineligible independent assays by run, acquisition, metric, unit and reason."""
    exclusion_columns = (
        AssayResult.run_id,
        AssayResult.acquisition_id,
        AssayResult.measurement_type_id,
        MeasurementType.code.label("variable_name"),
        _assay_effective_unit().label("unit_id"),
        reason.label("ineligibility_reason"),
    )
    return (
        independent.with_entities(*exclusion_columns, func.count().label("count"))
        .filter(reason.isnot(None))
        .group_by(*exclusion_columns)
        .all()
    )


def assay_quality_rows(
    independent: _AssayQuery,
    reason: ColumnElement[str | None],
    qualities: Sequence[str],
) -> list[Row[Acquisition, MeasurementType, UUID | None, str | None, int | None, str, int, UUID]]:
    """Count eligible independent assays outside the selected qualities by run and series."""
    effective_unit = _assay_effective_unit()
    method = cast(
        ColumnElement[str | None], func.coalesce(AssayResult.method, MeasurementType.method)
    )
    return (
        independent.with_entities(
            Acquisition,
            MeasurementType,
            effective_unit.label("unit_id"),
            method.label("method"),
            AssayResult.measurement_type_version,
            AssayResult.quality,
            func.count().label("count"),
            AssayResult.run_id,
        )
        .filter(reason.is_(None), AssayResult.quality.not_in(qualities))
        .group_by(
            Acquisition.id,
            MeasurementType.id,
            effective_unit,
            method,
            AssayResult.measurement_type_version,
            AssayResult.quality,
            AssayResult.run_id,
        )
        .all()
    )


def admitted_assays(
    independent: _AssayQuery,
    reason: ColumnElement[str | None],
    qualities: Sequence[str],
) -> _AssayQuery:
    """Select eligible independent assays of the requested qualities."""
    return independent.filter(reason.is_(None), AssayResult.quality.in_(qualities))


@dataclass(frozen=True, slots=True)
class AssayDescriptors:
    """Build assay series descriptors for a cohort on its per-run views."""

    units: Mapping[UUID, str]
    catalog_fingerprint: str
    views: Mapping[str, SeriesView]

    def descriptor(
        self,
        run_id: UUID,
        acquisition: Acquisition,
        metric: MeasurementType,
        version: int | None,
        unit_id: UUID | None,
        effective_method: str | None,
    ) -> SeriesDescriptor:
        """Describe one acquisition and metric in its run-specific view."""
        return SeriesDescriptor(
            acquisition=AcquisitionRead.model_validate(acquisition),
            metric_id=metric.id,
            metric_version=version,
            unit_id=unit_id,
            unit_symbol=self.units.get(unit_id) if unit_id is not None else None,
            method=effective_method,
            basis=metric.basis,
            catalog_fingerprint=self.catalog_fingerprint,
            view=self.views[str(run_id)],
        )

    def describe_rows(
        self,
        rows: Iterable[tuple[AssayResult, MeasurementType, Unit | None, Unit | None, Acquisition]],
        reasons: Mapping[UUID, str] | None = None,
    ) -> list[RunAssayPlotRecord]:
        """Attach plot descriptors and canonical status to stored results."""
        return [
            RunAssayPlotRecord(
                assay=result,
                descriptor=self.descriptor(
                    result.run_id,
                    acquisition,
                    metric,
                    result.measurement_type_version,
                    result.unit_id
                    if reasons is not None
                    else result.canonical_unit_id or metric.default_unit_id,
                    result.method or metric.method,
                ),
                metric_code=metric.code,
                metric_display_name=metric.name,
                canonical_status=canonical_status(result, metric),
                display_only_reason=reasons[result.id] if reasons is not None else None,
                unit_symbol=unit.symbol if unit is not None else None,
            )
            for result, metric, unit, _, acquisition in rows
        ]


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
) -> tuple[
    _RunCompanions, list[RunAssayPlotRecord], list[RunAssayPlotRecord], list[RunAssayPlotRecord]
]:
    """Read independent assay observations and chart annotations in the same snapshot.

    A censored result is counted under ``result_censored`` and returned only on
    ``assay_censored_results``, apart from the eligible ``assay_results``.
    """
    endpoints = list(islice(readings(db, run_id), COMPANION_ROW_LIMIT + 1))
    samples = db.query(Sample).filter(Sample.run_id == run_id)
    assays, projection, reason = assay_selection(
        db, [run_id], metric_codes=metric_codes, start_hours=start_hours, end_hours=end_hours
    )
    projected_count = assays.filter(projection).count()
    independent = assays.filter(~projection)
    eligibility_groups = assay_eligibility_rows(independent, reason)
    quality_groups = assay_quality_rows(independent, reason, qualities)
    admitted = admitted_assays(independent, reason, qualities)
    assay_total = admitted.count()
    censored = independent.filter(reason == RESULT_CENSORED, AssayResult.quality.in_(qualities))
    assay_censored_total = censored.count()
    assay_rows = (
        admitted.add_columns(Acquisition).order_by(AssayResult.id).limit(COMPANION_ROW_LIMIT).all()
    )
    censored_rows = (
        censored.add_columns(Acquisition).order_by(AssayResult.id).limit(COMPANION_ROW_LIMIT).all()
    )
    unit_ids = {row[1].default_unit_id for row in [*assay_rows, *censored_rows]}
    reported = independent.filter(
        reason.in_(REPORTABLE_REASONS),
        AssayResult.quality.in_(qualities),
        AssayResult.value_numeric.is_not(None),
    )
    reported_rows = (
        reported.add_columns(Acquisition, reason)
        .order_by(AssayResult.id)
        .limit(COMPANION_ROW_LIMIT)
        .all()
        if eligibility_groups
        else []
    )
    unit_ids.update(row[0].unit_id for row in reported_rows)
    unit_ids.update(row.unit_id for row in quality_groups)
    unit_ids.update(row.unit_id for row in eligibility_groups)
    units = (
        {
            identity: symbol
            for identity, symbol in db.query(Unit.id, Unit.symbol)
            .filter(Unit.id.in_(unit_ids - {None}))
            .all()
        }
        if unit_ids - {None}
        else {}
    )
    view = SeriesView(
        frame="run_relative", run_origin_ts_utc=run.origin_ts_utc, run_origin_kind=run.origin_kind
    )
    descriptors = AssayDescriptors(units, catalog_fingerprint, {str(run_id): view})
    quality_exclusions: list[dict[str, object]] = [
        {
            "descriptor": descriptors.descriptor(
                row_run_id, acquisition, metric, version, unit_id, effective_method
            ),
            "run_id": str(row_run_id),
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
            row_run_id,
        ) in quality_groups
    ]
    eligibility_exclusions: list[dict[str, object]] = [
        dict(row._mapping, unit=units.get(row.unit_id)) for row in eligibility_groups
    ]
    companions: _RunCompanions = {
        "endpoints": endpoints[:COMPANION_ROW_LIMIT],
        "endpoints_truncated": len(endpoints) > COMPANION_ROW_LIMIT,
        "samples": [
            sample_read(row) for row in samples.order_by(Sample.id).limit(COMPANION_ROW_LIMIT).all()
        ],
        "assay_projection_count": projected_count,
        "assay_eligibility_exclusions": eligibility_exclusions,
        "assay_quality_exclusions": quality_exclusions,
        "sample_total": samples.count(),
        "assay_result_total": assay_total,
        "reported_assay_total": reported.count()
        if len(reported_rows) == COMPANION_ROW_LIMIT
        else len(reported_rows),
        "assay_censored_total": assay_censored_total,
        "events": read_cohort_events(db, [str(run_id)], kinded_run_event_summary)[str(run_id)],
        "phases": read_cohort_phases(db, [str(run_id)])[str(run_id)],
    }
    return (
        companions,
        descriptors.describe_rows(assay_rows),
        descriptors.describe_rows(censored_rows),
        descriptors.describe_rows(
            [(r, m, u, c, a) for r, m, u, c, a, _ in reported_rows],
            {r.id: why for r, _, _, _, _, why in reported_rows if why is not None},
        ),
    )
