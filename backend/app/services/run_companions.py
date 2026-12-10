"""Assay observations, samples and chart annotations that accompany one run's series."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict
from uuid import UUID

from sqlalchemy import ColumnElement, Row, func
from sqlalchemy.orm import Query, Session, aliased

from app.core.elapsed import elapsed_hours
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
from app.schemas.runs import KindedRunEventSummary, ProcessPhaseRead, RunEventSummary
from app.schemas.samples import CanonicalStatus, SampleRead
from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView
from app.services.assay_reads import (
    assay_projection,
    assay_result_query,
    canonical_status,
    sample_read,
)
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import RESULT_CENSORED, run_assay_ineligibility_reason

COMPANION_ROW_LIMIT = 5000


class _RunCompanions(TypedDict):
    samples: list[SampleRead]
    assay_projection_count: int
    assay_eligibility_exclusions: list[dict[str, object]]
    assay_quality_exclusions: list[dict[str, object]]
    sample_total: int
    assay_result_total: int
    assay_censored_total: int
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


@dataclass(frozen=True, slots=True)
class RunAssayObservation:
    """An independent eligible assay result in its canonical unit on the run clock."""

    acquisition: AcquisitionRead
    metric_id: UUID
    metric_version: int | None
    unit_id: UUID | None
    unit: str | None
    method: str | None
    time_hours: float | None
    value: float | None
    quality: MeasurementQuality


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
    return KindedRunEventSummary(**run_event_summary(row).model_dump(), event_kind=row.event_kind)


def read_cohort_events[EventRead: RunEventSummary](
    db: Session, run_ids: Sequence[str], project: Callable[[RunEvent], EventRead]
) -> dict[str, list[EventRead]]:
    """Read cohort annotations in the same snapshot as the curves they overlay."""
    result: dict[str, list[EventRead]] = {run_id: [] for run_id in run_ids}
    for row in (
        db.query(RunEvent)
        .filter(RunEvent.run_id.in_(run_ids))
        .order_by(RunEvent.event_ts_utc.asc().nullsfirst(), RunEvent.created_at, RunEvent.id)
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


def _run_assay_selection(
    db: Session,
    run_id: UUID,
    *,
    metric_codes: Sequence[str] | None,
    start_hours: float | None = None,
    end_hours: float | None = None,
) -> tuple[
    Query[Row[tuple[AssayResult, MeasurementType, Unit | None, Unit | None]]],
    ColumnElement[bool],
    ColumnElement[str | None],
]:
    reason = run_assay_ineligibility_reason(
        AssayResult, MeasurementType, unit_fingerprints=unit_evidence_fingerprints(db)
    )
    projection = assay_projection()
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
    return assays, projection, reason


def read_run_assay_observations(
    db: Session,
    run_id: UUID,
    *,
    origin: datetime | None,
) -> Iterable[RunAssayObservation]:
    """Read eligible assay points at every quality from a workspace-checked run."""
    assays, projection, reason = _run_assay_selection(db, run_id, metric_codes=None)
    effective_unit = aliased(Unit)
    rows = (
        assays.filter(~projection, reason.is_(None))
        .outerjoin(
            effective_unit,
            effective_unit.id
            == func.coalesce(AssayResult.canonical_unit_id, MeasurementType.default_unit_id),
        )
        .with_entities(
            Acquisition,
            AssayResult.measurement_type_id,
            AssayResult.measurement_type_version,
            effective_unit.id,
            effective_unit.symbol,
            func.coalesce(AssayResult.method, MeasurementType.method),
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
        hours,
        instant,
        value,
        quality,
    ) in rows:
        if acquisition.id not in descriptors:
            descriptors[acquisition.id] = AcquisitionRead.model_validate(acquisition)
        if hours is None and instant is not None and origin is not None:
            hours = elapsed_hours(instant, origin)
        yield RunAssayObservation(
            acquisition=descriptors[acquisition.id],
            metric_id=metric_id,
            metric_version=version,
            unit_id=unit_id,
            unit=unit,
            method=method,
            time_hours=hours,
            value=value,
            quality=validate_quality_value(quality),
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
) -> tuple[_RunCompanions, list[RunAssayPlotRecord], list[RunAssayPlotRecord]]:
    """Read independent assay observations and chart annotations in the same snapshot.

    A censored result is counted under ``result_censored`` and returned only on
    ``assay_censored_results``, apart from the eligible ``assay_results``.
    """
    samples = db.query(Sample).filter(Sample.run_id == run_id)
    assays, projection, reason = _run_assay_selection(
        db, run_id, metric_codes=metric_codes, start_hours=start_hours, end_hours=end_hours
    )
    projected_count = assays.filter(projection).count()
    independent = assays.filter(~projection)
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
    censored = independent.filter(reason == RESULT_CENSORED, AssayResult.quality.in_(qualities))
    assay_censored_total = censored.count()
    assay_rows = (
        admitted.add_columns(Acquisition).order_by(AssayResult.id).limit(COMPANION_ROW_LIMIT).all()
    )
    censored_rows = (
        censored.add_columns(Acquisition).order_by(AssayResult.id).limit(COMPANION_ROW_LIMIT).all()
    )
    unit_ids = {row[1].default_unit_id for row in [*assay_rows, *censored_rows]}
    unit_ids.update(row.unit_id for row in quality_groups)
    unit_ids.update(row["unit_id"] for row in eligibility_exclusions)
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

    def descriptor(
        acquisition: Acquisition,
        metric: MeasurementType,
        version: int | None,
        unit_id: UUID | None,
        effective_method: str | None,
    ) -> SeriesDescriptor:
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

    def described(
        rows: Iterable[tuple[AssayResult, MeasurementType, Unit | None, Unit | None, Acquisition]],
    ) -> list[RunAssayPlotRecord]:
        return [
            RunAssayPlotRecord(
                assay=result,
                descriptor=descriptor(
                    acquisition,
                    metric,
                    result.measurement_type_version,
                    result.canonical_unit_id or metric.default_unit_id,
                    result.method or metric.method,
                ),
                metric_code=metric.code,
                metric_display_name=metric.name,
                canonical_status=canonical_status(result, metric),
                unit_symbol=unit.symbol if unit is not None else None,
            )
            for result, metric, unit, _, acquisition in rows
        ]

    quality_exclusions: list[dict[str, object]] = [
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
    companions: _RunCompanions = {
        "samples": [
            sample_read(row) for row in samples.order_by(Sample.id).limit(COMPANION_ROW_LIMIT).all()
        ],
        "assay_projection_count": projected_count,
        "assay_eligibility_exclusions": eligibility_exclusions,
        "assay_quality_exclusions": quality_exclusions,
        "sample_total": samples.count(),
        "assay_result_total": assay_total,
        "assay_censored_total": assay_censored_total,
        "events": read_cohort_events(db, [str(run_id)], kinded_run_event_summary)[str(run_id)],
        "phases": read_cohort_phases(db, [str(run_id)])[str(run_id)],
    }
    return companions, described(assay_rows), described(censored_rows)
