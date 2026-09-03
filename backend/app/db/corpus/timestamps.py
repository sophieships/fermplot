"""Single-UPDATE absolute-timestamp writes for corpus runs, which ingest with relative hours."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

# Rows already matching the anchor are skipped so a repeat pass writes nothing.
_STALE_MEASUREMENTS = """
    measurements.run_id = :run_id
    AND measurements.time_hours IS NOT NULL
    AND measurements.ts_utc IS DISTINCT FROM
        :run_start + measurements.time_hours * INTERVAL '1 hour'
"""

_MEASUREMENT_UPDATE = text(
    f"""
    UPDATE measurements
    SET ts_utc = :run_start + measurements.time_hours * INTERVAL '1 hour',
        time_source = 'synthetic',
        timezone = COALESCE(:timezone_name, measurements.timezone)
    WHERE {_STALE_MEASUREMENTS}
    """
)

_MEASUREMENT_COUNT = text(f"SELECT COUNT(*) FROM measurements WHERE {_STALE_MEASUREMENTS}")

_MEASUREMENT_SPAN = text("SELECT MAX(time_hours) FROM measurements WHERE run_id = :run_id")


def apply_measurement_timestamps(
    db: Session,
    *,
    run_id: UUID,
    run_start: datetime,
    timezone_name: str | None = None,
) -> int:
    """Stamp one run's measurements at ``run_start + time_hours``.

    Returns:
        How many rows the statement changed.
    """
    result = db.execute(
        _MEASUREMENT_UPDATE,
        {"run_id": run_id, "run_start": run_start, "timezone_name": timezone_name},
    )
    return result.rowcount or 0


def count_measurements_needing_timestamps(
    db: Session,
    *,
    run_id: UUID,
    run_start: datetime,
) -> int:
    """Return how many of one run's measurements the anchor would restamp."""
    return int(db.execute(_MEASUREMENT_COUNT, {"run_id": run_id, "run_start": run_start}).scalar())


def measurement_span_hours(db: Session, *, run_id: UUID) -> float | None:
    """Return the largest measurement offset on a run, or None when it has none."""
    return db.execute(_MEASUREMENT_SPAN, {"run_id": run_id}).scalar()
