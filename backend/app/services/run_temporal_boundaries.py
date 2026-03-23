"""Helpers for deriving persisted run temporal boundaries."""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, Literal, Protocol

from sqlalchemy.orm import Session

from app.models.domain import DataSource, Measurement, Run

logger = logging.getLogger(__name__)


class MeasurementTimeLike(Protocol):
    """Measurement fields required for temporal boundary derivation."""

    ts_utc: datetime | None
    time_hours: float | None


@dataclass(frozen=True)
class TemporalBoundaryResult:
    """Derived run boundary timestamps and the source used to compute them."""

    start_ts_utc: datetime | None
    end_ts_utc: datetime | None
    source: Literal["absolute", "relative"] | None = None

    def __post_init__(self) -> None:
        """Validate co-nullity of start and end timestamps."""
        if (self.start_ts_utc is None) != (self.end_ts_utc is None):
            raise ValueError("start and end must both be set or both be None")


def _as_utc(value: datetime | None) -> datetime | None:
    """Normalize datetimes to timezone-aware UTC values."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _warn(active_logger: logging.Logger, message: str, *args: object) -> None:
    """Emit a warning even if the selected logger has been muted by test state."""
    if active_logger.isEnabledFor(logging.WARNING) and not active_logger.disabled:
        active_logger.warning(message, *args)
        return

    logging.getLogger().warning(message, *args)


def derive_run_temporal_boundaries(
    measurements: Iterable[MeasurementTimeLike],
    upload_anchor_ts_utc: datetime | None,
    *,
    run_id: str | None = None,
    log: logging.Logger | None = None,
) -> TemporalBoundaryResult:
    """Derive run start/end timestamps using the ingestion fallback chain.

    Fallback order:
    1. Absolute measurement timestamps (`ts_utc`) win when present.
    2. Relative-only measurements use `upload_anchor_ts_utc + time_hours`.
    3. Runs with no usable measurements stay NULL and emit a warning.
    """
    active_logger = log or logger
    measurement_list = list(measurements)
    absolute_timestamps = sorted(
        _as_utc(measurement.ts_utc)
        for measurement in measurement_list
        if measurement.ts_utc is not None
    )
    if absolute_timestamps:
        return TemporalBoundaryResult(
            start_ts_utc=absolute_timestamps[0],
            end_ts_utc=absolute_timestamps[-1],
            source="absolute",
        )

    relative_hours = sorted(
        measurement.time_hours
        for measurement in measurement_list
        if measurement.time_hours is not None
    )
    anchor = _as_utc(upload_anchor_ts_utc)
    if relative_hours and anchor is not None:
        return TemporalBoundaryResult(
            start_ts_utc=anchor + timedelta(hours=relative_hours[0]),
            end_ts_utc=anchor + timedelta(hours=relative_hours[-1]),
            source="relative",
        )

    if relative_hours:
        _warn(
            active_logger,
            "Run %s has only relative measurement times and no upload anchor; "
            "leaving temporal boundaries NULL",
            run_id or "<unknown>",
        )
    else:
        _warn(
            active_logger,
            "Run %s has no measurements with usable time data; "
            "leaving temporal boundaries NULL",
            run_id or "<unknown>",
        )

    return TemporalBoundaryResult(
        start_ts_utc=None,
        end_ts_utc=None,
        source=None,
    )


def get_run_upload_anchor_ts_utc(
    session: Session,
    run_id: str | uuid.UUID,
) -> datetime | None:
    """Return the earliest ingestion timestamp available for a run."""
    row = (
        session.query(DataSource.ingested_at)
        .filter(
            DataSource.run_id == run_id,
            DataSource.ingested_at.isnot(None),
        )
        .order_by(DataSource.ingested_at.asc())
        .first()
    )
    if row is None:
        return None
    return _as_utc(row[0])


def refresh_run_temporal_boundaries(
    session: Session,
    run: Run,
    *,
    overwrite_existing: bool = True,
    dry_run: bool = False,
    log: logging.Logger | None = None,
) -> TemporalBoundaryResult | None:
    """Recompute and optionally persist run temporal boundaries from measurements."""
    active_logger = log or logger
    if (
        not overwrite_existing
        and run.run_start_ts_utc is not None
        and run.run_end_ts_utc is not None
    ):
        active_logger.info(
            "Run %s already has temporal boundaries; skipping",
            run.id,
        )
        return None

    measurements = (
        session.query(Measurement)
        .filter(Measurement.run_id == run.id)
        .all()
    )
    result = derive_run_temporal_boundaries(
        measurements,
        get_run_upload_anchor_ts_utc(session, run.id),
        run_id=str(run.id),
        log=active_logger,
    )

    if dry_run:
        return result

    # Guard against overwriting non-NULL boundaries with NULL
    if (
        run.run_start_ts_utc is not None
        and result.start_ts_utc is None
        and not overwrite_existing
    ):
        active_logger.warning(
            "Run %s has existing boundaries but new result is NULL; "
            "skipping update",
            run.id,
        )
        return result

    run.run_start_ts_utc = result.start_ts_utc
    run.run_end_ts_utc = result.end_ts_utc
    return result
