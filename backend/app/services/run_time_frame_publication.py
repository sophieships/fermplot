"""Move a run's persisted time frame onto one ingestion generation that succeeded."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Run, RunOriginKind
from app.services.run_temporal_boundaries import (
    project_relative_frame_timestamps,
    refresh_run_temporal_boundaries,
    synchronize_derived_run_origin,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunTimeFramePublication:
    """What publishing one successful generation did to the run's persisted time frame.

    ``rows_rebased`` counts points, process phases and samples; ``rows_projected`` counts
    points.
    """

    origin_ts_utc: datetime | None
    origin_changed: bool
    rows_rebased: int
    rows_projected: int


def publish_run_time_frame(
    session: Session,
    run_id,
    candidate_ts_utc: datetime | None,
) -> RunTimeFramePublication:
    """Move one run's persisted time frame onto a generation that already succeeded.

    Ingestion parses against the origin it read but writes none of it, so this is
    the only place a failed attempt could otherwise have left the run rebased
    against rows it never published.
    """
    run = session.execute(select(Run).where(Run.id == run_id).with_for_update()).scalar_one()
    origin_result = (
        synchronize_derived_run_origin(session, run, candidate_ts_utc)
        if candidate_ts_utc is not None
        else None
    )
    rows_projected = (
        project_relative_frame_timestamps(session, run)
        if run.origin_kind == RunOriginKind.DECLARED
        else 0
    )
    refresh_run_temporal_boundaries(session, run, log=logger)
    session.flush()
    return RunTimeFramePublication(
        origin_ts_utc=run.origin_ts_utc.astimezone(UTC) if run.origin_ts_utc is not None else None,
        origin_changed=origin_result.changed if origin_result else False,
        rows_rebased=origin_result.rows_rebased if origin_result else 0,
        rows_projected=rows_projected,
    )
