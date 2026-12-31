"""Move a run's persisted time frame onto one ingestion generation that succeeded."""

import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import CodedError
from app.models.domain import DataSource, IngestionJob, Run, RunOriginKind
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

    origin_changed: bool
    rows_rebased: int
    rows_projected: int


class RunOriginChanged(CodedError, RuntimeError):
    """The run's origin is no longer the one a generation's parse measured its hours from."""

    code = "run_origin_changed"


def publish_run_time_frame(
    session: Session,
    run_id: UUID,
    candidate_ts_utc: datetime | None,
    parsed_origin: tuple[datetime | None, str | None],
    *,
    source_id: UUID | None = None,
) -> RunTimeFramePublication:
    """Move one run's persisted time frame onto a generation that already succeeded.

    Ingestion parses against the origin it read but writes none of it, so this is
    the only place a failed attempt could otherwise have left the run rebased
    against rows it never published. ``parsed_origin`` is the run's origin instant
    and kind as the generation's parse read them.

    Raises:
        RunOriginChanged: The run's origin moved after the parse read it.
        RunOriginHoursDisagree: The run's first derived origin disagrees with the hours
            supplied for a stored sample.
    """
    run = session.execute(
        select(Run)
        .where(Run.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    if (run.origin_ts_utc, run.origin_kind) != parsed_origin:
        raise RunOriginChanged(f"Run {run.id}'s origin changed after the source was parsed")
    replacing = (
        source_id is not None
        and candidate_ts_utc is not None
        and run.origin_ts_utc is None
        and session.scalar(
            select(
                select(DataSource.id)
                .where(DataSource.run_id == run.id, DataSource.replaced_by_id == source_id)
                .exists()
            )
        )
        is True
    )
    origin_result = (
        synchronize_derived_run_origin(session, run, candidate_ts_utc, replacing=replacing)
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
        origin_changed=origin_result.changed if origin_result else False,
        rows_rebased=origin_result.rows_rebased if origin_result else 0,
        rows_projected=rows_projected,
    )


def publish_ingestion_time_frame(
    session: Session,
    job: IngestionJob,
    source: DataSource,
    parsed_origin: tuple[datetime | None, str | None],
) -> None:
    """Publish a successful generation's time frame and the source revision it used."""
    details = dict(job.step_details or {})
    parse = dict(details.get("parse") or {})
    candidate = parse.get("origin_candidate_ts_utc")
    published = publish_run_time_frame(
        session,
        source.run_id,
        datetime.fromisoformat(candidate) if isinstance(candidate, str) else None,
        parsed_origin,
        source_id=source.id,
    )
    parse["origin_rebased"] = published.origin_changed
    parse["origin_rows_rebased"] = published.rows_rebased
    parse["relative_rows_projected"] = published.rows_projected
    details["parse"] = parse
    if source.channel_rules_revision_id is not None:
        details["published_profile_revision_id"] = str(source.channel_rules_revision_id)
    job.step_details = details
    session.flush()
