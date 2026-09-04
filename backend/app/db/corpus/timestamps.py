"""Read-only timestamp diagnostics for corpus runs ingested with relative hours."""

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

_MEASUREMENT_COUNT = text(f"SELECT COUNT(*) FROM measurements WHERE {_STALE_MEASUREMENTS}")


def count_measurements_needing_timestamps(
    db: Session,
    *,
    run_id: UUID,
    run_start: datetime,
) -> int:
    """Return how many of one run's measurements the anchor would restamp."""
    return int(db.execute(_MEASUREMENT_COUNT, {"run_id": run_id, "run_start": run_start}).scalar())
