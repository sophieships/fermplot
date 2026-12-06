"""Lookup of the phase or event instance a spec window names on one run."""

from typing import Literal, cast
from uuid import UUID

from sqlalchemy import Row, select
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.models.domain import ProcessPhase, RunEvent
from app.schemas.scientific_specs import (
    EventSelector,
    PhaseSelector,
    RunEventBinding,
    UniqueEventType,
)
from app.services.event_anchors import event_type_matches
from app.services.scientific_methods import ReasonCode


def window_row(
    db: Session,
    model: type[ProcessPhase | RunEvent],
    selector: PhaseSelector | EventSelector,
    run_id: UUID,
    label: Literal["phase", "event"],
) -> tuple[Row[tuple[object, ...]], None] | tuple[None, ReasonCode]:
    """Find the one phase or event a window selector names on a run, or why there is none."""
    event_model = cast(type[RunEvent], model)
    phase_model = cast(type[ProcessPhase], model)
    columns = (
        (model.id, event_model.event_ts_utc, event_model.event_kind)
        if label == "event"
        else (
            model.id,
            phase_model.start_event_id,
            phase_model.end_event_id,
            phase_model.start_ts_utc,
            phase_model.end_ts_utc,
            phase_model.start_time_hours,
            phase_model.end_time_hours,
        )
    )
    if selector.policy == "explicit_per_run:v1":
        binding = next((item for item in selector.bindings if item.run_id == run_id), None)
        if binding is None:
            return None, ReasonCode(f"{label}_binding_missing")
        identity = getattr(binding, f"{label}_id")
        row = db.execute(
            select(*columns).where(model.id == identity, model.run_id == run_id)
        ).one_or_none()
        if row is None:
            raise workspace_not_found()
        if (
            isinstance(binding, RunEventBinding)
            and binding.event_kind is not None
            and row.event_kind != binding.event_kind
        ):
            return None, ReasonCode.EVENT_KIND_MISMATCH
        return row, None
    if selector.policy == "unique_event_kind:v1":
        match = event_model.event_kind == selector.event_kind
    elif isinstance(selector, UniqueEventType):
        match = event_type_matches(event_model.event_type, selector.event_type)
    else:
        match = phase_model.phase_type == selector.phase_type
    rows = list(
        db.execute(
            select(*columns).where(model.run_id == run_id, match).order_by(model.id).limit(2)
        )
    )
    if not rows:
        return None, ReasonCode(f"{label}_missing")
    if len(rows) > 1:
        return None, ReasonCode(f"{label}_repeated")
    return rows[0], None
