"""Build-and-flush writers for samples and assay results; the caller commits and audits."""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.assay_rows import Censoring
from app.core.clock import utc_now
from app.core.quality import ASSAY_QUALITY_BEFORE_RULES, classify_reading
from app.core.withdrawal_kinds import (
    WITHDRAWAL_KIND_DEFAULT,
    WITHDRAWAL_KIND_ORIGIN,
    WithdrawalKind,
)
from app.models.domain import (
    AcquisitionSourceSegment,
    AssayResult,
    MeasurementType,
    Run,
    Sample,
    Unit,
)
from app.services.acquisitions import assay_result_origin, ensure_manual_acquisition
from app.services.quality_rules import RuleEngine, RulePoints
from app.services.run_frame_hours import hours_on_origin
from app.services.scientific_eligibility import UnitFingerprints, record_assay_unit_evidence
from app.services.unit_resolution import (
    UnitResolver,
    assay_canonical_value,
    assay_species_basis,
)


def lock_assay_metrics(db: Session, metric_ids: Collection[UUID]) -> None:
    """Hold the resolved metrics stable while the caller writes results and checks the epoch."""
    if metric_ids:
        db.execute(
            select(MeasurementType.id)
            .where(MeasurementType.id.in_(metric_ids))
            .order_by(MeasurementType.id)
            .with_for_update(read=True)
        )


def withdrawal_kind_origin(kind: WithdrawalKind | None, actor: str) -> dict[str, str | int]:
    """Attribute a declared withdrawal kind to its actor, or record the default rule."""
    if kind is None:
        return WITHDRAWAL_KIND_ORIGIN.copy()
    return {"kind": "person", "actor": actor, "at": utc_now().isoformat()}


def create_sample(
    db: Session,
    *,
    actor: str = "system",
    run_id: UUID | str,
    run_origin: datetime | None,
    sample_code: str,
    sample_name: str | None = None,
    sample_time_hours: float | None = None,
    sample_ts_utc: datetime | None = None,
    sample_ts_raw: str | None = None,
    timezone: str | None = None,
    time_source: str = "manual",
    source_type: str | None = None,
    phase_label: str | None = None,
    volume_ml: float | None = None,
    withdrawal_kind: WithdrawalKind | None = None,
    storage_condition: dict[str, Any] | None = None,
    data_source_id: UUID | str | None = None,
    ingestion_job_id: UUID | str | None = None,
    metadata: dict[str, Any] | None = None,
) -> Sample:
    """Build and flush one sample on a run whose row the caller has locked.

    Raises:
        ElapsedHoursDisagree: Supplied hours disagree with the timestamp on ``run_origin``.
    """
    sample = Sample(
        run_id=run_id,
        data_source_id=data_source_id,
        ingestion_job_id=ingestion_job_id,
        sample_code=sample_code,
        sample_name=sample_name,
        sample_time_hours=hours_on_origin(
            "sample_time_hours", sample_ts_utc, run_origin, sample_time_hours
        ),
        manual_time_hours=sample_time_hours if source_type != "csv_upload" else None,
        sample_ts_utc=sample_ts_utc,
        sample_ts_raw=sample_ts_raw,
        timezone=timezone,
        time_source=time_source,
        source_type=source_type,
        phase_label=phase_label,
        volume_ml=volume_ml,
        withdrawal_kind=withdrawal_kind or WITHDRAWAL_KIND_DEFAULT,
        kind_origin=withdrawal_kind_origin(withdrawal_kind, actor),
        storage_condition=storage_condition,
        sample_metadata=metadata,
    )
    db.add(sample)
    db.flush()
    return sample


def create_assay_result(
    db: Session,
    *,
    workspace_id: UUID | None,
    sample: Sample,
    metric: MeasurementType,
    unit: Unit | None,
    resolver: UnitResolver,
    catalogue_fingerprint: str,
    species_fingerprints: UnitFingerprints | None = None,
    value_numeric: float | None = None,
    censoring: Censoring | None = None,
    value_text: str | None = None,
    value_json: dict[str, Any] | list[Any] | None = None,
    method: str | None = None,
    aliquot: str | None = None,
    injection: str | None = None,
    repeat_ordinal: int | None = None,
    preparation: str | None = None,
    dilution_factor: float | None = None,
    quality: str = "good",
    result_metadata: dict[str, Any] | None = None,
    data_source_id: UUID | str | None = None,
    ingestion_job_id: UUID | str | None = None,
    acquisition_source_segment: AcquisitionSourceSegment | None = None,
) -> AssayResult:
    """Build and flush one offline assay result without committing.

    The value is also stored in the analyte's canonical unit, so the assay reads and the
    chart overlay never depend on a conversion done later. With ``species_fingerprints``,
    the catalog's fingerprints and the species formulas read with them, a numeric value in
    the root paired with the canonical one converts through the analyte's species;
    without them, such a value is refused. The caller supplies the resolver and the
    fingerprints: a CSV file writes hundreds of results and the catalog is read once.

    Raises:
        AssayUnitIncompatibleError: the unit cannot convert to the canonical unit.
        ValueError: the configured canonical unit is missing or fails its binding checks.
    """
    result_id = uuid4()
    if data_source_id is None:
        if acquisition_source_segment is not None or ingestion_job_id is not None:
            raise ValueError("A manual assay cannot carry source-generation identity")
        run = db.get(Run, sample.run_id)
        if run is None or run.workspace_id != workspace_id:
            raise ValueError("A manual assay requires its owning run and workspace")
        acquisition = ensure_manual_acquisition(
            db, run=run, measurement_type_id=metric.id, method=method
        )
        acquisition_id = acquisition.id
        segment_id = None
        origin = {"kind": "manual_entry", "entry_id": str(result_id)}
        previous_ordinal = db.scalar(
            select(func.max(AssayResult.repeat_ordinal)).where(
                AssayResult.acquisition_id == acquisition_id,
                AssayResult.sample_id == sample.id,
                AssayResult.measurement_type_id == metric.id,
            )
        )
        repeat_ordinal = (previous_ordinal or 0) + 1
    else:
        segment = acquisition_source_segment
        if (
            segment is None
            or str(segment.data_source_id) != str(data_source_id)
            or str(segment.run_id) != str(sample.run_id)
            or segment.workspace_id != workspace_id
        ):
            raise ValueError("An imported assay requires its source's acquisition mapping")
        acquisition_id = segment.acquisition_id
        segment_id = segment.id
        origin = assay_result_origin(
            data_source_id,
            sample.id,
            metric.id,
            aliquot=aliquot,
            injection=injection,
            repeat_ordinal=repeat_ordinal,
        )
    result = AssayResult(
        id=result_id,
        sample_id=sample.id,
        run_id=sample.run_id,
        data_source_id=data_source_id,
        ingestion_job_id=ingestion_job_id,
        acquisition_id=acquisition_id,
        acquisition_source_segment_id=segment_id,
        observation_origin=origin,
        measurement_type_id=metric.id,
        measurement_type_version=metric.current_version,
        unit_id=unit.id if unit is not None else None,
        value_numeric=value_numeric,
        censoring=censoring,
        value_text=value_text,
        value_json=value_json,
        method=method,
        aliquot=aliquot,
        injection=injection,
        repeat_ordinal=repeat_ordinal,
        preparation=preparation,
        dilution_factor=dilution_factor,
        quality=quality,
        result_metadata=result_metadata or None,
    )
    convert_assay_value(
        result,
        metric,
        unit,
        resolver,
        catalogue_fingerprint,
        species_fingerprints,
    )
    db.add(result)
    db.flush()
    return result


def convert_assay_value(
    result: AssayResult,
    metric: MeasurementType,
    unit: Unit | None,
    resolver: UnitResolver,
    catalogue_fingerprint: str,
    species_fingerprints: UnitFingerprints | None,
) -> None:
    """Store the canonical value and unit evidence for the result's reported value."""
    canonical_unit = resolver.canonical_unit(metric)
    basis = (
        None
        if species_fingerprints is None or result.value_numeric is None
        else assay_species_basis(metric, canonical_unit, unit, species_fingerprints.formulas)
    )
    canonical_value = assay_canonical_value(
        metric, canonical_unit, unit, result.value_numeric, basis
    )
    if basis is not None and species_fingerprints is not None:
        catalogue_fingerprint = species_fingerprints.through_species[str(metric.id)]
    result.canonical_value_numeric = canonical_value
    result.canonical_unit_id = (
        canonical_unit.id if canonical_unit is not None and canonical_value is not None else None
    )
    record_assay_unit_evidence(
        result,
        metric,
        unit,
        canonical_unit,
        catalogue_fingerprint=catalogue_fingerprint,
        basis=basis,
    )
    apply_assay_quality_rules(result, metric)


def apply_assay_quality_rules(result: AssayResult, metric: MeasurementType) -> None:
    """Refresh metric flags and derive quality from the assay's reported quality."""
    value = (
        result.value_numeric if metric.default_unit_id is None else result.canonical_value_numeric
    )
    evaluations = (
        RuleEngine().evaluate(
            RulePoints.of([0.0], [value]), metric, metric.quality_rules, single_value_only=True
        )
        if result.censoring is None and classify_reading(value) == "finite"
        else []
    )
    metadata = dict(result.result_metadata or {})
    original_quality = metadata.pop(ASSAY_QUALITY_BEFORE_RULES, result.quality or "good")
    result.quality = original_quality
    if original_quality == "good" and any(flag["removes_reading"] for flag in evaluations):
        metadata[ASSAY_QUALITY_BEFORE_RULES] = original_quality
        result.quality = "suspect"
    result.validation_flags = [flag["flag"] for flag in evaluations] or None
    result.result_metadata = metadata or None
