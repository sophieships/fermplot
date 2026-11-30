"""The metric and unit normalisation binds one source channel to, before it writes a mapping."""

import logging
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.record_producers import RecordProducer
from app.models.domain import ChannelIgnoreReason, MeasurementType, UnitResolutionState
from app.services.metric_resolver import MetricResolver
from app.services.unit_resolution import UnitResolver

logger = logging.getLogger(__name__)

PROFILE_METHOD = "profile"

_METHODS = {
    "resolved": "exact",
    "fuzzy": "fuzzy",
    "auto_created": "auto_created",
    "ambiguous": "fuzzy",
    "fallback": "fallback",
    "unresolved": "unresolved",
}


@dataclass(frozen=True)
class ColumnResolution:
    """What a new metric mapping of one channel records.

    Attributes:
        metric: The metric the channel binds to, or None when it binds none.
        method: The mapping's resolution method.
        confidence: The metric resolver's score for the channel's label.
        candidates: The metric codes a fuzzy or ambiguous resolution weighed.
        unit_id: The unit the channel's symbol names, or the metric's default unit when
            the source gave none.
        unit_state: How the unit was settled.
        unit_origin: What supplied the unit.
        ignore_reason: Why a channel rule ignores the channel, which then binds nothing.
    """

    metric: MeasurementType | None
    method: str
    confidence: float
    candidates: list[str] | None
    unit_id: UUID | None
    unit_state: UnitResolutionState
    unit_origin: str | None
    ignore_reason: ChannelIgnoreReason | None = None


def resolve_column(
    db: Session,
    producer: RecordProducer,
    metrics: MetricResolver,
    units: UnitResolver,
    column_name: str,
    unit_symbol: str | None,
) -> ColumnResolution | None:
    """Return the metric and unit normalisation binds a channel to.

    Returns:
        The resolution, or None for a code the producer resolves but the catalogue no
        longer holds, a channel normalisation skips.
    """
    code, status, candidates = producer.resolve_variable(column_name)
    # Only the resolver may bind a private header to a global metric.
    # A standardized review slug can collide with a global code.
    metric = None
    if status in ("resolved", "fuzzy"):
        metric = db.query(MeasurementType).filter(MeasurementType.code == code).first()
        if metric is None:
            logger.warning(
                "No metric type found for resolved code %s (column %s)", code, column_name
            )
            return None
    resolution = units.resolve_stated(unit_symbol)
    unit_state = resolution.state
    unit_id = resolution.unit.id if resolution.unit is not None else None
    unit_origin = "header" if resolution.unit is not None else None
    # A default is adopted only when the header supplied no unit at all; an
    # unresolved symbol never inherits one (#634).
    if (
        unit_state is UnitResolutionState.ABSENT
        and metric is not None
        and metric.default_unit_id is not None
    ):
        unit_id = metric.default_unit_id
        unit_state = UnitResolutionState.ABSENT_DEFAULT
        unit_origin = "metric_default"
    return ColumnResolution(
        metric=metric,
        method=_METHODS.get(status, "fallback"),
        confidence=metrics.resolve(producer.column_label(column_name)).confidence,
        candidates=candidates or None,
        unit_id=unit_id,
        unit_state=unit_state,
        unit_origin=unit_origin,
    )
