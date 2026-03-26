"""Endpoints for run-centric data access."""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.quality import parse_quality_filter, quality_matches_filter
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AuditAction, Measurement, Run, RunEvent
from app.schemas.auth import Principal
from app.schemas.runs import (
    RunDataResponse,
    RunDataVariable,
    RunDetail,
    RunEventCreate,
    RunEventsResponse,
    RunEventSummary,
    RunListResponse,
    RunSummary,
)
from app.services.audit import log_event

router = APIRouter()


@router.get("/runs", response_model=RunListResponse)
@limiter.limit(DATA_LIMIT)
async def list_runs(
    request: Request,
    status: str | None = Query(None),
    experiment_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """List runs with optional filtering and pagination."""
    query = db.query(Run)

    if status:
        query = query.filter(Run.status == status)
    if experiment_id:
        query = query.filter(Run.experiment_id == experiment_id)

    total = query.count()
    runs = query.order_by(Run.created_at.desc()).offset(offset).limit(limit).all()

    return RunListResponse(
        runs=[
            RunSummary(
                id=str(r.id),
                name=r.name,
                status=r.status,
                timezone=r.timezone,
                run_start_ts_utc=r.run_start_ts_utc,
                run_end_ts_utc=r.run_end_ts_utc,
                created_at=r.created_at,
                experiment_id=str(r.experiment_id) if r.experiment_id else None,
            )
            for r in runs
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/runs/{run_id}", response_model=RunDetail)
@limiter.limit(DATA_LIMIT)
async def get_run(
    request: Request,
    run_id: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Get detailed information about a specific run."""
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(404, "Run not found")

    return RunDetail(
        id=str(run.id),
        name=run.name,
        description=run.description,
        status=run.status,
        timezone=run.timezone,
        run_start_ts_utc=run.run_start_ts_utc,
        run_end_ts_utc=run.run_end_ts_utc,
        metadata=run.run_metadata,
        experiment_id=str(run.experiment_id) if run.experiment_id else None,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


@router.get("/runs/{run_id}/data", response_model=RunDataResponse)
@limiter.limit(DATA_LIMIT)
async def get_run_data(
    request: Request,
    run_id: str,
    max_points: int = Query(1000, ge=10, le=10000),
    quality: str | None = Query(None, description="Comma-separated quality values."),
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Get time-series data for a run."""
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(404, "Run not found")

    try:
        allowed_qualities = parse_quality_filter(quality)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    filters = [Measurement.run_id == run_id]
    if allowed_qualities is not None:
        filters.append(Measurement.quality.in_(allowed_qualities))

    rows = (
        db.query(Measurement)
        .filter(*filters)
        .order_by(
            Measurement.measurement_metadata["variable_name"].astext,
            Measurement.time_hours,
        )
        .all()
    )

    variables_dict: dict = {}
    time_set: set[float] = set()

    for r in rows:
        if not quality_matches_filter(getattr(r, "quality", "good"), allowed_qualities):
            continue
        if r.time_hours is None or r.value_numeric is None:
            continue
        time_set.add(r.time_hours)

        meta = r.measurement_metadata or {}
        var_name = meta.get("variable_name")
        if not var_name:
            continue

        if var_name not in variables_dict:
            variables_dict[var_name] = {
                "variable_name": var_name,
                "variable_display_name": meta.get("variable_display_name") or var_name,
                "unit": meta.get("unit_symbol"),
                "times": [],
                "values": [],
            }
        variables_dict[var_name]["times"].append(r.time_hours)
        variables_dict[var_name]["values"].append(r.value_numeric)

    unified_time = sorted(time_set)

    # Downsample to max_points by selecting evenly-spaced indices
    if len(unified_time) > max_points:
        step = len(unified_time) / max_points
        keep_indices = {int(i * step) for i in range(max_points)}
        keep_times = {unified_time[i] for i in keep_indices}
        unified_time = [unified_time[i] for i in sorted(keep_indices)]
    else:
        keep_times = None  # no filtering needed

    variables = [
        RunDataVariable(
            variable_name=v["variable_name"],
            variable_display_name=v["variable_display_name"],
            unit=v["unit"],
            times=(
                [t for t in v["times"] if t in keep_times]
                if keep_times is not None
                else v["times"]
            ),
            values=(
                [val for t, val in zip(v["times"], v["values"]) if t in keep_times]
                if keep_times is not None
                else v["values"]
            ),
        )
        for v in variables_dict.values()
    ]

    return RunDataResponse(
        run_id=str(run.id),
        run_name=run.name,
        unified_time=unified_time,
        variables=variables,
        metadata=run.run_metadata,
    )


@router.get("/runs/{run_id}/events", response_model=RunEventsResponse)
@limiter.limit(DATA_LIMIT)
async def get_run_events(
    request: Request,
    run_id: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Get all events for a run."""
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(404, "Run not found")

    events = (
        db.query(RunEvent)
        .filter(RunEvent.run_id == run_id)
        .order_by(RunEvent.event_ts_utc.asc().nullsfirst(), RunEvent.created_at.asc())
        .all()
    )

    return RunEventsResponse(
        run_id=str(run.id),
        events=[
            RunEventSummary(
                id=str(e.id),
                event_type=e.event_type,
                event_ts_utc=e.event_ts_utc,
                time_source=e.time_source,
                description=e.description,
                created_at=e.created_at,
                created_by=e.created_by,
            )
            for e in events
        ],
        total=len(events),
    )


@router.post("/runs/{run_id}/events", response_model=RunEventSummary)
@limiter.limit(WRITE_LIMIT)
async def create_run_event(
    request: Request,
    run_id: str,
    event: RunEventCreate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Create a new event for a run (requires authentication)."""
    run = db.query(Run).filter(Run.id == run_id).first()
    if not run:
        raise HTTPException(404, "Run not found")

    db_event = RunEvent(
        run_id=run.id,
        event_type=event.event_type,
        event_ts_utc=event.event_ts_utc,
        event_ts_raw=event.event_ts_raw,
        time_source=event.time_source,
        timezone=event.timezone,
        description=event.description,
        event_metadata=event.metadata,
        created_by=actor.display_name,
    )
    db.add(db_event)
    db.flush()

    log_event(
        db,
        actor=actor.display_name,
        action=AuditAction.CREATE,
        target_type="run_event",
        target_id=str(db_event.id),
        after={
            "run_id": str(run_id),
            "event_type": event.event_type,
            "event_ts_utc": str(event.event_ts_utc) if event.event_ts_utc else None,
        },
        request=request,
    )
    db.commit()

    return RunEventSummary(
        id=str(db_event.id),
        event_type=db_event.event_type,
        event_ts_utc=db_event.event_ts_utc,
        time_source=db_event.time_source,
        description=db_event.description,
        created_at=db_event.created_at,
        created_by=db_event.created_by,
    )
