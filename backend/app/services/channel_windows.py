"""Hour windows and declared phases as masks over the points of a stored channel."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ProcessPhase
from app.services.channel_fetch import EPOCH, MICROSECOND, NO_INSTANT, StoredChannel

PhaseWindow = tuple[float | None, float | None, int | None, int | None]


def _microseconds(instant: datetime) -> int:
    return (instant - EPOCH) // MICROSECOND


def phase_windows(
    db: Session, run_ids: Sequence[str | UUID], phase_type: str
) -> dict[UUID, list[PhaseWindow]]:
    """Return each run's phases of one type as hour bounds and instant bounds."""
    windows: dict[UUID, list[PhaseWindow]] = {}
    for run_id, start, end, start_ts, end_ts in db.execute(
        select(
            ProcessPhase.run_id,
            ProcessPhase.start_time_hours,
            ProcessPhase.end_time_hours,
            ProcessPhase.start_ts_utc,
            ProcessPhase.end_ts_utc,
        ).where(ProcessPhase.run_id.in_(run_ids), ProcessPhase.phase_type == phase_type)
    ):
        windows.setdefault(run_id, []).append(
            (
                start,
                end,
                None if start_ts is None else _microseconds(start_ts),
                None if end_ts is None else _microseconds(end_ts),
            )
        )
    return windows


def within(
    values: NDArray[np.float64] | NDArray[np.int64],
    lower: float | int | None,
    upper: float | int | None,
) -> NDArray[np.bool_]:
    """Mark the values inside a closed range; a bound of None is open."""
    inside = np.ones(values.size, dtype=np.bool_)
    if lower is not None:
        inside &= values >= lower
    if upper is not None:
        inside &= values <= upper
    return inside


def in_phase(stored: StoredChannel, windows: list[PhaseWindow]) -> NDArray[np.bool_]:
    """Mark the points a declared phase holds on both of the clocks it bounds."""
    inside = np.zeros(stored.time_hours.size, dtype=np.bool_)
    for start, end, start_instant, end_instant in windows:
        matched = within(stored.time_hours, start, end)
        if start_instant is not None or end_instant is not None:
            matched &= stored.instants != NO_INSTANT
            matched &= within(stored.instants, start_instant, end_instant)
        inside |= matched
    return inside
