"""Helpers for deterministic run event anchor resolution."""

from typing import Sequence
from uuid import UUID

from sqlalchemy import SQLColumnExpression, func
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.domain import RunEvent
from app.schemas.series import EventAnchorResolution

# PostgreSQL `trim` strips spaces only; both sides strip this set so SQL and Python agree.
_EVENT_TYPE_WHITESPACE = " \t\n\r\f\v"


def event_type_matches(column: SQLColumnExpression[str], event_type: str) -> ColumnElement[bool]:
    """Match an event type trimmed of whitespace and lower-cased, as every event lookup does."""
    stored = func.lower(func.btrim(column, _EVENT_TYPE_WHITESPACE))
    return stored == _normalize_event_type(event_type)


def _normalize_event_type(event_type: str) -> str:
    return event_type.strip(_EVENT_TYPE_WHITESPACE).lower()


def resolve_event_anchor_alignment_inputs(
    db: Session,
    run_ids: Sequence[str],
    event_type: str,
) -> list[EventAnchorResolution]:
    """Resolve the earliest matching event per run, in input order, with explicit misses."""
    normalized_run_ids = list(dict.fromkeys(str(run_id) for run_id in run_ids))
    normalized_event_type = _normalize_event_type(event_type)
    if not normalized_run_ids:
        return []

    events = (
        db.query(RunEvent)
        .filter(
            RunEvent.run_id.in_(normalized_run_ids),
            event_type_matches(RunEvent.event_type, normalized_event_type),
        )
        .order_by(
            RunEvent.run_id,
            RunEvent.event_ts_utc.asc().nullslast(),
            RunEvent.created_at.asc(),
            RunEvent.id.asc(),
        )
        .all()
    )

    first_event_by_run: dict[str, RunEvent] = {}
    for event in events:
        run_id = str(event.run_id)
        first_event_by_run.setdefault(run_id, event)

    resolved = []
    for run_id in normalized_run_ids:
        event = first_event_by_run.get(run_id)
        event_ts = event.event_ts_utc if event is not None else None
        resolved.append(
            EventAnchorResolution(
                run_id=UUID(run_id),
                event_type=normalized_event_type,
                status="missing"
                if event is None
                else "missing_timestamp"
                if event_ts is None
                else "found",
                event_id=event.id if event is not None else None,
                event_ts_utc=event_ts,
            )
        )
    return resolved
