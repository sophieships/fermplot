"""Recent workspace activity for the dashboard, with bulk loads collapsed into one event."""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.engine import Row
from sqlalchemy.orm import Session

from app.core.authorization import require_workspace_viewer, scope_workspace_query
from app.core.rate_limit import DATA_LIMIT, limiter
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.db.database import get_db
from app.models.domain import AnalysisRun, Run
from app.schemas.activity import ActivityEvent, ActivityResponse
from app.schemas.auth import Principal

router = APIRouter()

BURST_GAP = timedelta(minutes=5)
SCAN_BATCH = 500


def _bursts[RunIdT: UUID | None](
    kind: Literal["runs", "analyses"],
    rows: Iterable[Row[tuple[RunIdT, str, datetime]]],
    limit: int,
) -> list[ActivityEvent]:
    """Group rows (newest first) whose neighbours are at most BURST_GAP apart.

    Stops reading once `limit` bursts are closed, so an old history is never scanned.
    Times are converted to UTC first: aware datetimes sharing a session zone subtract as
    wall-clock times, which is wrong across a daylight-saving change.
    """
    events: list[ActivityEvent] = []
    current: ActivityEvent | None = None
    for row in rows:
        created_at = row.created_at.astimezone(UTC)
        if current is not None and current.earliest_at - created_at <= BURST_GAP:
            current.count += 1
            current.earliest_at = created_at
            current.run_id = None
            current.label = None
            continue
        if current is not None:
            events.append(current)
            if len(events) == limit:
                return events
        current = ActivityEvent(
            kind=kind,
            count=1,
            latest_at=created_at,
            earliest_at=created_at,
            run_id=str(row.run_id) if row.run_id is not None else None,
            label=row.label,
        )
    if current is not None:
        events.append(current)
    return events


@router.get(
    "/activity",
    response_model=ActivityResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_activity(
    request: Request,
    limit: int = Query(6, ge=1, le=20),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ActivityResponse:
    """List the newest runs added and analyses run, one event per burst.

    Rows of one kind created at most five minutes after the previous one belong to the
    same event, so a corpus load of 180 runs is one event with `count` 180. An event of
    one row carries its run and a label (the run name, or the analysis type). Archived
    runs are excluded, matching `GET /api/runs`.
    """
    runs = (
        scope_workspace_query(
            db.query(Run.id.label("run_id"), Run.name.label("label"), Run.created_at),
            Run.workspace_id,
            actor,
        )
        .filter(Run.status != ARCHIVED_RUN_STATUS)
        .order_by(Run.created_at.desc(), Run.id.desc())
        .yield_per(SCAN_BATCH)
    )
    analyses = (
        scope_workspace_query(
            db.query(
                AnalysisRun.run_id.label("run_id"),
                AnalysisRun.analysis_type.label("label"),
                AnalysisRun.created_at,
            ),
            AnalysisRun.workspace_id,
            actor,
        )
        .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
        .yield_per(SCAN_BATCH)
    )
    events = _bursts("runs", runs, limit) + _bursts("analyses", analyses, limit)
    events.sort(key=lambda event: event.latest_at, reverse=True)
    return ActivityResponse(events=events[:limit])
