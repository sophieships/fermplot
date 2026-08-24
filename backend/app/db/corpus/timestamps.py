"""Set-based absolute-timestamp writes for synthetic corpus measurements.

Corpus CSVs carry relative hours only, so nothing in the ingestion path can give
a corpus run an absolute clock: ``ts_utc`` stays NULL and the run's boundaries
fall back to the upload time. Each corpus run does have one true anchor — the
t=0 its manifest places it at — and these statements project that anchor across
the run's measurements in a single UPDATE, which is what makes stamping millions
of rows affordable for both the loader and
:mod:`app.db.backfill_corpus_timestamps`.

The update is idempotent: rows already holding the value the anchor implies are
left untouched, so a second pass writes nothing.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

# Rows whose ts_utc does not already match the anchor; skipping the rest is what
# makes a repeat pass write nothing.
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
