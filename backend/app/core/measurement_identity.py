"""Helpers for reading curated measurements through metric identity."""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import and_, func, or_

from app.models.domain import Measurement, MeasurementType


def metric_code_expression():
    """Metric code expression with metadata fallback for legacy rows."""
    return func.coalesce(
        MeasurementType.code,
        Measurement.measurement_metadata["variable_name"].astext,
    )


def metric_filter(metric_codes: list[str], measurement_type_ids: Iterable[UUID]):
    """Match measurements by metric, as a predicate on the measurement row itself.

    The predicate is on `measurement_type_id`, not the joined type's code, so the planner
    can use the run/type/time index instead of filtering after the join (#594). A row
    with no type is identified by its metadata, per the metric-identity contract.
    """
    return or_(
        Measurement.measurement_type_id.in_(measurement_type_ids),
        and_(
            Measurement.measurement_type_id.is_(None),
            Measurement.measurement_metadata["variable_name"].astext.in_(metric_codes),
        ),
    )
