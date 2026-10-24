"""Lookup of the phase or event instance a spec window names on one run."""

from sqlalchemy import select

from app.core.authorization import workspace_not_found
from app.services.event_anchors import event_type_matches
from app.services.scientific_methods import ReasonCode


def window_row(db, model, selector, run_id, label):
    """Find the one phase or event a window selector names on a run, or why there is none."""
    columns = (
        (model.id, model.event_ts_utc)
        if label == "event"
        else (
            model.id,
            model.start_event_id,
            model.end_event_id,
            model.start_ts_utc,
            model.end_ts_utc,
            model.start_time_hours,
            model.end_time_hours,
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
        return row, None
    rows = list(
        db.execute(
            select(*columns)
            .where(
                model.run_id == run_id,
                event_type_matches(model.event_type, selector.event_type)
                if label == "event"
                else model.phase_type == selector.phase_type,
            )
            .order_by(model.id)
            .limit(2)
        )
    )
    if not rows:
        return None, ReasonCode(f"{label}_missing")
    if len(rows) > 1:
        return None, ReasonCode(f"{label}_repeated")
    return rows[0], None
