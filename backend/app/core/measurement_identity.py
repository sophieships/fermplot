"""Helpers for reading curated measurements through metric identity."""

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementType


@dataclass(frozen=True)
class MeasurementMetricIdentity:
    """Public metric identity resolved for one measurement row."""

    variable_name: str | None
    variable_display_name: str | None
    unit: str | None
    used_metadata_fallback: bool


def split_measurement_type_row(row):
    """Return a Measurement and optional joined MeasurementType from a query row."""
    if isinstance(row, Measurement) or hasattr(row, "measurement_metadata"):
        return row, None
    try:
        measurement, measurement_type = row
    except (TypeError, ValueError) as exc:
        raise TypeError("Expected Measurement or (Measurement, MeasurementType) row") from exc
    return measurement, measurement_type


def measurement_metric_identity(row) -> MeasurementMetricIdentity:
    """Resolve public metric identity from MeasurementType with metadata fallback."""
    measurement, measurement_type = split_measurement_type_row(row)
    metadata = measurement.measurement_metadata or {}
    metric_code = getattr(measurement_type, "code", None)
    variable_name = metric_code or metadata.get("variable_name")
    if not variable_name:
        return MeasurementMetricIdentity(
            variable_name=None,
            variable_display_name=None,
            unit=None,
            used_metadata_fallback=False,
        )

    display_name = (
        metadata.get("variable_display_name")
        or getattr(measurement_type, "name", None)
        or variable_name
    )
    return MeasurementMetricIdentity(
        variable_name=variable_name,
        variable_display_name=display_name,
        unit=metadata.get("unit_symbol"),
        used_metadata_fallback=not metric_code,
    )


def metric_code_expression():
    """Metric code expression with metadata fallback for legacy rows."""
    return func.coalesce(
        MeasurementType.code,
        Measurement.measurement_metadata["variable_name"].astext,
    )


def resolve_metric_type_ids(db: Session, metric_codes: list[str]) -> dict[str, UUID]:
    """Resolve the known metric codes to ids in one catalog query."""
    statement = select(MeasurementType.id, MeasurementType.code).where(
        MeasurementType.code.in_(metric_codes)
    )
    return {row.code: row.id for row in db.execute(statement)}


def metric_filter(metric_codes: list[str], measurement_type_ids: Iterable[UUID]):
    """Match measurements by metric, as a predicate on the measurement row itself.

    The predicate is on `measurement_type_id`, not on the joined type's code, so the
    planner can put the metric into the run/type/time index condition instead of reading
    every row of the run and filtering after the join (#594). Under FK integrity an id in
    the resolved set is exactly a type whose code was asked for; a row with no type is
    identified by its metadata, per the metric-identity contract.
    """
    return or_(
        Measurement.measurement_type_id.in_(measurement_type_ids),
        and_(
            Measurement.measurement_type_id.is_(None),
            Measurement.measurement_metadata["variable_name"].astext.in_(metric_codes),
        ),
    )
