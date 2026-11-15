"""Metric snapshots shared by catalog endpoints and reviewed operational changes."""

from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, MetricRevision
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
    "molar_mass",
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
)


def metric_snapshot(metric: MeasurementType) -> dict[str, object]:
    """Serialize every mutable catalog field captured in revision history."""
    return jsonable_encoder({field: getattr(metric, field) for field in SNAPSHOT_FIELDS})


def stage_metric_revision(
    db: Session, metric: MeasurementType, actor: object, snapshot: dict[str, object],
    *, change_note: str | None = None,
) -> MetricRevision:
    """Stage the pre-change state and increment its version in the caller's transaction."""
    revision = MetricRevision(
        measurement_type_id=metric.id, version=metric.current_version,
        changed_by=resolve_audit_actor_name(actor, context="metric revision", strict=True),
        snapshot=snapshot, change_note=change_note,
    )
    db.add(revision)
    metric.current_version += 1
    db.flush()
    return revision
