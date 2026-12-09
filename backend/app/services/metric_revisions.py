"""Metric snapshots shared by catalog endpoints and reviewed operational changes."""

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    Acquisition,
    AssayResult,
    MeasurementType,
    MetricHierarchy,
    MetricRevision,
)
from app.services.assay_reads import assay_projection
from app.services.audit_context import resolve_audit_actor_name
from app.services.sample_writes import apply_assay_quality_rules

SNAPSHOT_FIELDS = (
    "code",
    "name",
    "description",
    "default_unit_id",
    "data_type",
    "valid_range_min",
    "valid_range_max",
    "quality_rules",
    "metadata_schema",
    "method",
    "basis",
    "wavelength",
    "assay_type",
    "is_timeseries",
    "alternative_names",
    "measurement_category",
    "is_active",
    "is_reviewed",
    "analysis_role",
    "quantity_kind",
    "species",
    "reported_as",
)
_ASSAY_QUALITY_FIELDS = ("quality_rules", "valid_range_min", "valid_range_max", "default_unit_id")


def metric_snapshot(db: Session, metric: MeasurementType) -> dict[str, object]:
    """Serialize the mutable catalog fields and sub-metric links captured in revision history."""
    links = db.execute(
        select(MeasurementType.code, MetricHierarchy.priority)
        .join(MetricHierarchy, MetricHierarchy.child_metric_id == MeasurementType.id)
        .where(MetricHierarchy.parent_metric_id == metric.id)
        .order_by(MetricHierarchy.priority, MeasurementType.code)
    ).all()
    snapshot = {field: getattr(metric, field) for field in SNAPSHOT_FIELDS}
    snapshot["sub_metrics"] = [{"code": code, "priority": priority} for code, priority in links]
    return jsonable_encoder(snapshot)


def stage_metric_revision(
    db: Session,
    metric: MeasurementType,
    actor: object,
    snapshot: dict[str, object],
    *,
    change_note: str | None = None,
) -> MetricRevision:
    """Stage a metric revision and refresh affected assays in the caller's transaction."""
    revision = MetricRevision(
        measurement_type_id=metric.id,
        version=metric.current_version,
        changed_by=resolve_audit_actor_name(actor, context="metric revision", strict=True),
        snapshot=snapshot,
        change_note=change_note,
    )
    db.add(revision)
    metric.current_version += 1
    db.flush()
    if any(
        snapshot[field] != jsonable_encoder(getattr(metric, field))
        for field in _ASSAY_QUALITY_FIELDS
    ):
        db.refresh(metric, attribute_names=_ASSAY_QUALITY_FIELDS)
        _reevaluate_assays(db, metric)
    return revision


def _reevaluate_assays(db: Session, metric: MeasurementType) -> None:
    results = db.scalars(
        select(AssayResult)
        .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
        .where(AssayResult.measurement_type_id == metric.id, ~assay_projection())
        .execution_options(yield_per=500)
    )
    for batch in results.partitions():
        for result in batch:
            apply_assay_quality_rules(result, metric)
        db.flush()
