"""Shared build-flush-audit helpers for samples and assay results; callers own the transaction."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.assay_rows import Censoring
from app.core.elapsed import elapsed_hours
from app.models.domain import (
    AcquisitionSourceSegment,
    AssayResult,
    AuditAction,
    MeasurementType,
    Run,
    Sample,
    TargetType,
    Unit,
)
from app.services.acquisitions import assay_result_origin, create_manual_acquisition
from app.services.audit import log_event, warn_if_audit_not_staged
from app.services.audit_context import AuditContext
from app.services.scientific_eligibility import record_assay_unit_evidence
from app.services.unit_resolution import UnitResolver, assay_canonical_value


def project_sample_hours(db: Session, sample: Sample) -> None:
    """Fill absent elapsed hours against the locked owning run's current origin."""
    if sample.sample_time_hours is not None or sample.sample_ts_utc is None:
        return
    run = (
        db.query(Run).filter(Run.id == sample.run_id)
        .populate_existing().with_for_update().one()
    )
    if run.origin_ts_utc is not None:
        timestamp = sample.sample_ts_utc
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        sample.sample_time_hours = elapsed_hours(timestamp, run.origin_ts_utc)


def create_sample(
    db: Session,
    *,
    ctx: AuditContext,
    workspace_id: UUID | None,
    run_id: UUID | str,
    sample_code: str,
    sample_name: str | None = None,
    sample_time_hours: float | None = None,
    sample_ts_utc: datetime | None = None,
    sample_ts_raw: str | None = None,
    timezone: str | None = None,
    time_source: str = "manual",
    source_type: str | None = None,
    phase_label: str | None = None,
    data_source_id: UUID | str | None = None,
    ingestion_job_id: UUID | str | None = None,
    audit_idempotency_key: str | None = None,
    metadata: dict[str, Any] | None = None,
    operation: str = "create_run_sample",
    strict: bool | None = None,
) -> Sample:
    """Build, flush, and audit one run-scoped sample without committing.

    ``strict`` is passed to the audit write; a command handler sets it so a dropped audit
    row aborts the command instead of being logged.
    """
    sample = Sample(
        run_id=run_id,
        data_source_id=data_source_id,
        ingestion_job_id=ingestion_job_id,
        sample_code=sample_code,
        sample_name=sample_name,
        sample_time_hours=sample_time_hours,
        sample_ts_utc=sample_ts_utc,
        sample_ts_raw=sample_ts_raw,
        timezone=timezone,
        time_source=time_source,
        source_type=source_type,
        phase_label=phase_label,
        sample_metadata=metadata,
    )
    project_sample_hours(db, sample)
    db.add(sample)
    db.flush()
    audit_written = log_event(
        db,
        ctx=ctx,
        action=AuditAction.CREATE,
        target_type=TargetType.SAMPLE,
        target_id=str(sample.id),
        after={
            "run_id": str(run_id),
            "sample_code": sample.sample_code,
            "sample_time_hours": sample.sample_time_hours,
            "time_source": sample.time_source,
        },
        workspace_id=workspace_id,
        idempotency_key=audit_idempotency_key,
        strict=strict,
    )
    warn_if_audit_not_staged(
        audit_written,
        action=AuditAction.CREATE,
        target_type=TargetType.SAMPLE,
        target_id=str(sample.id),
        operation=operation,
        details={"run_id": str(run_id), "sample_code": sample.sample_code},
    )
    return sample


def create_assay_result(
    db: Session,
    *,
    ctx: AuditContext,
    workspace_id: UUID | None,
    sample: Sample,
    metric: MeasurementType,
    unit: Unit | None,
    resolver: UnitResolver,
    catalogue_fingerprint: str,
    measurement_type_version: int | None = None,
    value_numeric: float | None = None,
    censoring: Censoring | None = None,
    value_text: str | None = None,
    value_json: dict[str, Any] | list[Any] | None = None,
    method: str | None = None,
    preparation: str | None = None,
    dilution_factor: float | None = None,
    quality: str = "good",
    result_metadata: dict[str, Any] | None = None,
    data_source_id: UUID | str | None = None,
    ingestion_job_id: UUID | str | None = None,
    acquisition_source_segment: AcquisitionSourceSegment | None = None,
    audit_idempotency_key: str | None = None,
    operation: str = "create_assay_result",
    strict: bool | None = None,
) -> AssayResult:
    """Build, flush, and audit one offline assay result without committing.

    The value is also stored in the analyte's canonical unit, so the assay reads and the
    chart overlay never depend on a conversion done later. The caller supplies the
    resolver: a CSV file writes hundreds of results and the catalog is read once.

    Raises:
        AssayUnitIncompatibleError: the unit shares no dimension with the analyte's
            canonical unit, so nothing is written.
        ValueError: the analyte names a unit the catalog no longer holds.
    """
    canonical_unit = resolver.canonical_unit(metric)
    canonical_value = assay_canonical_value(metric, canonical_unit, unit, value_numeric)
    result_id = uuid4()
    if data_source_id is None:
        if acquisition_source_segment is not None or ingestion_job_id is not None:
            raise ValueError("A manual assay cannot carry source-generation identity")
        run = db.get(Run, sample.run_id)
        if run is None or run.workspace_id != workspace_id:
            raise ValueError("A manual assay requires its owning run and workspace")
        acquisition = create_manual_acquisition(db, run=run, entry_id=result_id)
        acquisition_id = acquisition.id
        segment_id = None
        origin = {"kind": "manual_entry", "entry_id": str(result_id)}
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
        origin = assay_result_origin(data_source_id, sample.id, metric.id)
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
        measurement_type_version=measurement_type_version or metric.current_version,
        unit_id=unit.id if unit is not None else None,
        canonical_unit_id=(
            canonical_unit.id
            if canonical_unit is not None and canonical_value is not None
            else None
        ),
        value_numeric=value_numeric,
        censoring=censoring,
        canonical_value_numeric=canonical_value,
        value_text=value_text,
        value_json=value_json,
        method=method,
        preparation=preparation,
        dilution_factor=dilution_factor,
        quality=quality,
        result_metadata=result_metadata or None,
    )
    record_assay_unit_evidence(
        result, metric, unit, canonical_unit, catalogue_fingerprint=catalogue_fingerprint
    )
    db.add(result)
    db.flush()
    audit_written = log_event(
        db,
        ctx=ctx,
        action=AuditAction.CREATE,
        target_type=TargetType.ASSAY_RESULT,
        target_id=str(result.id),
        after={
            "sample_id": str(sample.id),
            "run_id": str(sample.run_id),
            "measurement_type_id": str(metric.id),
            "metric_code": metric.code,
            "unit_id": str(unit.id) if unit is not None else None,
        },
        workspace_id=workspace_id,
        idempotency_key=audit_idempotency_key,
        strict=strict,
    )
    warn_if_audit_not_staged(
        audit_written,
        action=AuditAction.CREATE,
        target_type=TargetType.ASSAY_RESULT,
        target_id=str(result.id),
        operation=operation,
        details={"sample_id": str(sample.id), "metric_code": metric.code},
    )
    return result
