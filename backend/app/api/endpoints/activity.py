"""Workspace activity aggregates for the dashboard's daily charts."""

from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import Date, cast, func
from sqlalchemy.orm import Query as OrmQuery, Session

from app.core.authorization import require_workspace_viewer, scope_workspace_query
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import DataSource, IngestionJob, Run
from app.schemas.activity import ActivityDay, ActivityResponse
from app.schemas.auth import Principal
from app.schemas.runs import ARCHIVED_RUN_STATUS

router = APIRouter()

#: Window `GET /api/activity` covers when the caller names neither bound.
DEFAULT_ACTIVITY_WINDOW_DAYS = 14
#: Widest window one request may aggregate; the response holds a row per day.
MAX_ACTIVITY_WINDOW_DAYS = 366


def _as_utc(moment: datetime) -> datetime:
    """Read a bound that arrived without an offset as UTC, matching the buckets."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _utc_day(column):
    """The UTC calendar date a `timestamptz` column falls on."""
    return cast(func.timezone("UTC", column), Date)


def _counts_by_day(query: OrmQuery, column) -> dict[date, int]:
    """Run one GROUP BY per source so a busy day is counted, never sampled."""
    day = _utc_day(column)
    rows = query.with_entities(day.label("day"), func.count().label("count")).group_by(day).all()
    return {row.day: row.count for row in rows}


def _resolve_window(
    since: datetime | None,
    until: datetime | None,
) -> tuple[datetime, datetime]:
    """Fill in the default window and reject one no response could hold."""
    resolved_until = _as_utc(until) if until is not None else datetime.now(timezone.utc)
    if since is None:
        first_day = resolved_until.date() - timedelta(days=DEFAULT_ACTIVITY_WINDOW_DAYS - 1)
        resolved_since = datetime.combine(first_day, time.min, tzinfo=timezone.utc)
    else:
        resolved_since = _as_utc(since)

    if resolved_since > resolved_until:
        raise HTTPException(status_code=422, detail="since must not be after until")
    span_days = (resolved_until.date() - resolved_since.date()).days + 1
    if span_days > MAX_ACTIVITY_WINDOW_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"activity windows cannot exceed {MAX_ACTIVITY_WINDOW_DAYS} days",
        )
    return resolved_since, resolved_until


@router.get(
    "/activity",
    response_model=ActivityResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_activity(
    request: Request,
    since: datetime | None = Query(None),
    until: datetime | None = Query(None),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Count runs created and ingestion jobs started per day for the workspace.

    Days are UTC calendar days, because the dashboard chart plots UTC days and a
    server-local bucketing would file the same event under a different bar than the
    axis label it sits under. A bound that arrives without an offset is read as UTC.

    Both bounds are inclusive instants and both default: `until` to now, `since` to
    midnight UTC ``DEFAULT_ACTIVITY_WINDOW_DAYS`` days earlier. The response carries a
    row for every UTC day from `since` to `until` inclusive, zero-filled, so a caller
    can plot it without knowing which days had activity. A partial day at either end
    counts only the rows inside the bounds.

    The counts come from a GROUP BY per source rather than from a page of rows, so
    they do not clip at a page size the way client-side bucketing did (#534). Archived
    runs are excluded, matching `GET /api/runs` and `GET /api/runs/facets`.
    """
    resolved_since, resolved_until = _resolve_window(since, until)

    runs_by_day = _counts_by_day(
        scope_workspace_query(db.query(Run), Run.workspace_id, actor).filter(
            Run.status != ARCHIVED_RUN_STATUS,
            Run.created_at >= resolved_since,
            Run.created_at <= resolved_until,
        ),
        Run.created_at,
    )
    # Ingestion jobs carry no workspace of their own; their data source does, which is
    # the same join `GET /api/ingestions` scopes through.
    ingestions_by_day = _counts_by_day(
        scope_workspace_query(
            db.query(IngestionJob).join(DataSource, IngestionJob.data_source_id == DataSource.id),
            DataSource.workspace_id,
            actor,
        ).filter(
            IngestionJob.created_at >= resolved_since,
            IngestionJob.created_at <= resolved_until,
        ),
        IngestionJob.created_at,
    )

    days: list[ActivityDay] = []
    current = resolved_since.date()
    last = resolved_until.date()
    while current <= last:
        days.append(
            ActivityDay(
                day=current,
                runs=runs_by_day.get(current, 0),
                ingestions=ingestions_by_day.get(current, 0),
            )
        )
        current += timedelta(days=1)

    return ActivityResponse(since=resolved_since, until=resolved_until, days=days)
