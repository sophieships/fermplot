"""Helpers for deterministic run event anchor resolution."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Sequence

from sqlalchemy import func
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.domain import RunEvent

EventAnchorStatus = Literal["found", "missing", "missing_timestamp"]

# PostgreSQL `trim` strips spaces only; both sides strip this set so SQL and Python agree.
_EVENT_TYPE_WHITESPACE = " \t\n\r\f\v"


@dataclass(frozen=True)
class EventAnchorAlignmentInput:
    """Resolved event anchor data for one run."""

    run_id: str
    event_type: str
    status: EventAnchorStatus
    event_id: str | None = None
    event_ts_utc: datetime | None = None


def event_type_matches(column, event_type: str) -> ColumnElement[bool]:
    """Match an event type trimmed of whitespace and lower-cased, as every event lookup does."""
    stored = func.lower(func.btrim(column, _EVENT_TYPE_WHITESPACE))
    return stored == _normalize_event_type(event_type)


def _normalize_event_type(event_type: str) -> str:
    return event_type.strip(_EVENT_TYPE_WHITESPACE).lower()


def resolve_event_anchor_alignment_inputs(
    db: Session,
    run_ids: Sequence[str],
    event_type: str,
) -> list[EventAnchorAlignmentInput]:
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
        )
        .all()
    )

    first_event_by_run: dict[str, RunEvent] = {}
    for event in sorted(events, key=_anchor_sort_key):
        run_id = str(event.run_id)
        first_event_by_run.setdefault(run_id, event)

    resolved = []
    for run_id in normalized_run_ids:
        event = first_event_by_run.get(run_id)
        if event is None:
            resolved.append(
                EventAnchorAlignmentInput(
                    run_id=run_id,
                    event_type=normalized_event_type,
                    status="missing",
                )
            )
            continue
        if event.event_ts_utc is None:
            resolved.append(
                EventAnchorAlignmentInput(
                    run_id=run_id,
                    event_type=normalized_event_type,
                    status="missing_timestamp",
                    event_id=str(event.id),
                )
            )
            continue
        resolved.append(
            EventAnchorAlignmentInput(
                run_id=run_id,
                event_type=normalized_event_type,
                status="found",
                event_id=str(event.id),
                event_ts_utc=event.event_ts_utc,
            )
        )
    return resolved


def _anchor_sort_key(event: RunEvent) -> tuple[str, bool, float, float]:
    """Sort timestamped anchors before missing-timestamp candidates."""
    return (
        str(event.run_id),
        event.event_ts_utc is None,
        _datetime_sort_value(event.event_ts_utc),
        _datetime_sort_value(event.created_at),
    )


def _datetime_sort_value(value: datetime | None) -> float:
    if value is None:
        return float("inf")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()
