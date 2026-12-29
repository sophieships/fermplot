"""Endpoint for reviewing a run's stored points."""

import math
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.admission import get_scientific_db
from app.auth import (
    parse_id_or_not_found,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.quality import quality_matches_filter, requested_quality_filter
from app.core.rate_limit import DATA_LIMIT, limiter
from app.models.domain import CHANNEL_QUALITY_CODES, MeasurementChannel, MeasurementType, Run
from app.schemas.auth import Principal
from app.schemas.bioprocess import FlaggedPointsResponse, StoredPointRead, StoredPointsResponse
from app.schemas.common import FiniteFloat
from app.services.channel_fetch import (
    EPOCH,
    MICROSECOND,
    NO_INSTANT,
    StoredChannel,
    fetch_stored_channels,
)
from app.services.flagged_channel_points import list_flagged_points

router = APIRouter()


def visible_run(db: Session, actor: Principal, run_id: str) -> Run:
    """Return the run, or raise the generic not-found refusal when the actor cannot see it."""
    run = (
        scope_workspace_query(db.query(Run), Run.workspace_id, actor)
        .filter(Run.id == parse_id_or_not_found(run_id))
        .first()
    )
    if run is None:
        raise workspace_not_found()
    return run


def _channel_points(
    stored: StoredChannel,
    automatic_quality: list[int] | None,
    flag_detail: dict[str, Any] | None,
) -> list[StoredPointRead]:
    channel = stored.channel
    points = []
    for position in range(stored.row_index.size):
        time_hours = float(stored.time_hours[position])
        if math.isnan(time_hours):
            continue
        row_index = int(stored.row_index[position])
        instant = int(stored.instants[position])
        unavailable = bool(stored.unavailable[position])
        points.append(
            StoredPointRead(
                run_id=str(channel.run_id),
                data_source_id=str(channel.data_source_id),
                column_name=channel.column_name,
                row_index=row_index,
                measurement_type_id=str(channel.measurement_type_id),
                measurement_type_version=channel.measurement_type_version,
                variable_name=stored.metric_code,
                unit=stored.unit,
                unit_resolution=channel.unit_resolution,
                time_hours=time_hours,
                ts_utc=None if instant == NO_INSTANT else EPOCH + instant * MICROSECOND,
                value_numeric=None if unavailable else float(stored.stored_value[position]),
                quality=CHANNEL_QUALITY_CODES[
                    automatic_quality[position] if automatic_quality is not None else 0
                ],
                validation_flags=(flag_detail or {}).get(str(row_index)),
                curated_value_numeric=None if unavailable else float(stored.value[position]),
                curated_quality=CHANNEL_QUALITY_CODES[stored.quality[position]],
            )
        )
    return points


@router.get(
    "/data/normalized",
    response_model=StoredPointsResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_normalized_data(
    request: Request,
    run_id: str = Query(...),
    quality: str | None = Query(None, description="Comma-separated quality values."),
    measurement_type_id: UUID | None = Query(None),
    start_hours: FiniteFloat | None = Query(None),
    end_hours: FiniteFloat | None = Query(None),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> StoredPointsResponse:
    """Return the run's stored points for quality review, each with its curated state.

    The quality filter applies to the point's curated quality. The metric and the
    inclusive hour bounds, when given, narrow the points.
    """
    allowed_qualities = requested_quality_filter(quality)
    run = visible_run(db, actor, run_id)
    metric_codes = None
    if measurement_type_id is not None:
        metric_codes = db.scalars(
            select(MeasurementType.code).where(MeasurementType.id == measurement_type_id)
        ).all()
    channels = fetch_stored_channels(
        db,
        run.workspace_id,
        run_ids=[run.id],
        metric_codes=metric_codes,
        start_hours=start_hours,
        end_hours=end_hours,
        include_source_value=False,
    )
    automatic = {
        channel_id: (automatic_quality, flag_detail)
        for channel_id, automatic_quality, flag_detail in db.execute(
            select(
                MeasurementChannel.id, MeasurementChannel.quality, MeasurementChannel.flag_detail
            ).where(MeasurementChannel.id.in_([stored.channel.id for stored in channels]))
        )
    }
    ranked = sorted(
        (
            (stored.metric_code_rank, point.time_hours, order, point)
            for order, stored in enumerate(channels)
            for point in _channel_points(stored, *automatic[stored.channel.id])
            if (start_hours is None or point.time_hours >= start_hours)
            and (end_hours is None or point.time_hours <= end_hours)
            and quality_matches_filter(point.curated_quality, allowed_qualities)
        ),
        key=lambda entry: entry[:3],
    )
    measurements = [point for *_, point in ranked]
    return StoredPointsResponse(run_id=run_id, total=len(measurements), measurements=measurements)


@router.get(
    "/runs/{run_id}/flagged-points",
    response_model=FlaggedPointsResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_flagged_points(
    request: Request,
    run_id: str,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    data_source_id: UUID | None = Query(None),
    column_name: str | None = Query(None, pattern=r"^[^\x00]+$"),
    row_index: int | None = Query(None, ge=0, le=2_147_483_647),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> FlaggedPointsResponse:
    """List a run's flagged channel readings and the rules or action behind them."""
    return list_flagged_points(
        db,
        visible_run(db, actor, run_id),
        limit=limit,
        offset=offset,
        data_source_id=data_source_id,
        column_name=column_name,
        row_index=row_index,
    )
