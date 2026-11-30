"""Metric snapshots shared by catalog endpoints and reviewed operational changes."""

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, MetricHierarchy, MetricRevision
from app.services.audit_context import resolve_audit_actor_name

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
    """Stage the pre-change state and increment its version in the caller's transaction."""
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
    return revision
