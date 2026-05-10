"""Helpers for deterministic run event anchor resolution."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Sequence

from sqlalchemy.orm import Session

from app.models.domain import RunEvent

EventAnchorStatus = Literal["found", "missing", "missing_timestamp"]


@dataclass(frozen=True)
class EventAnchorAlignmentInput:
    """Resolved event anchor data for one run."""

    run_id: str
    event_type: str
    status: EventAnchorStatus
    event_id: str | None = None
    event_ts_utc: datetime | None = None


def resolve_event_anchor_alignment_inputs(
    db: Session,
    run_ids: Sequence[str],
    event_type: str,
) -> list[EventAnchorAlignmentInput]:
    """Resolve one event anchor per run in input order.

    The first matching event per run is selected by timestamp and creation time.
    Runs without an event, or with an event lacking a timestamp, are returned as
    explicit missing records so comparison code can warn or fail deterministically.
    """
    normalized_run_ids = list(dict.fromkeys(str(run_id) for run_id in run_ids))
    normalized_event_type = event_type.strip().lower()
    if not normalized_run_ids:
        return []

    events = (
        db.query(RunEvent)
        .filter(
            RunEvent.run_id.in_(normalized_run_ids),
            RunEvent.event_type == normalized_event_type,
        )
        .order_by(
            RunEvent.run_id,
            RunEvent.event_ts_utc.asc().nullsfirst(),
            RunEvent.created_at.asc(),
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
