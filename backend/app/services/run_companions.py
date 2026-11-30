"""Assay observations, samples and chart annotations that accompany one run's series."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from uuid import UUID

from sqlalchemy import and_, false, func, or_
from sqlalchemy.orm import Session

from app.models.domain import (
    Acquisition,
    AssayResult,
    MeasurementType,
    Run,
    Sample,
    Unit,
)
from app.schemas.samples import AssayResultRead
from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView
from app.services.assay_reads import assay_result_query, assay_result_read, sample_read
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import RESULT_CENSORED, run_assay_ineligibility_reason
from app.services.series_queries import read_cohort_events, read_cohort_phases

COMPANION_ROW_LIMIT = 5000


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
    """Read independent assay observations and chart annotations in the same snapshot.

    A censored result is counted under ``result_censored`` and returned only on
    ``assay_censored_results``, apart from the eligible ``assay_results``.
    """
    samples = db.query(Sample).filter(Sample.run_id == run_id)
    reason = run_assay_ineligibility_reason(
        AssayResult, MeasurementType, unit_fingerprints=unit_evidence_fingerprints(db)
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
        dict(db.query(Unit.id, Unit.symbol).filter(Unit.id.in_(unit_ids - {None})).all())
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
    ) -> list[AssayResultRead]:
        reads = []
        for result, metric, unit, canonical_unit, acquisition in rows:
            result_read = assay_result_read(result, metric, unit, canonical_unit)
            result_read.descriptor = descriptor(
                acquisition,
                metric,
                result.measurement_type_version,
                result.canonical_unit_id or metric.default_unit_id,
                result.method or metric.method,
            )
            reads.append(result_read)
        return reads

    assay_results = described(assay_rows)
    assay_censored_results = described(censored_rows)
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
            sample_read(row) for row in samples.order_by(Sample.id).limit(COMPANION_ROW_LIMIT).all()
        ],
        "assay_results": assay_results,
        "assay_censored_results": assay_censored_results,
        "assay_projection_count": projected_count,
        "assay_eligibility_exclusions": eligibility_exclusions,
        "assay_quality_exclusions": quality_exclusions,
        "sample_total": samples.count(),
        "assay_result_total": assay_total,
        "assay_censored_total": assay_censored_total,
        "events": read_cohort_events(db, [str(run_id)])[str(run_id)],
        "phases": read_cohort_phases(db, [str(run_id)])[str(run_id)],
    }
