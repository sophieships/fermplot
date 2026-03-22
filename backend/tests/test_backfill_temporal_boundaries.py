"""Tests for temporal boundary backfill helpers."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.models.domain import Run
from scripts.backfill_temporal_boundaries import backfill_run_temporal_boundaries


def test_backfill_is_idempotent():
    """Repeated backfill calls should only update a run once."""
    run = Run(
        id=uuid4(),
        name="run-1",
        status="completed",
        timezone="UTC",
    )
    run.run_start_ts_utc = None
    run.run_end_ts_utc = None

    session = MagicMock()

    with patch(
        "scripts.backfill_temporal_boundaries.compute_run_temporal_boundaries",
        return_value=MagicMock(
            run_start_ts_utc=datetime(2025, 1, 1, 8, 0, tzinfo=timezone.utc),
            run_end_ts_utc=datetime(2025, 1, 1, 12, 0, tzinfo=timezone.utc),
            source="absolute_timestamps",
        ),
    ) as compute_boundaries:
        first_updated = backfill_run_temporal_boundaries(session, run)
        second_updated = backfill_run_temporal_boundaries(session, run)

    assert first_updated is True
    assert second_updated is False
    assert run.run_start_ts_utc == datetime(2025, 1, 1, 8, 0, tzinfo=timezone.utc)
    assert run.run_end_ts_utc == datetime(2025, 1, 1, 12, 0, tzinfo=timezone.utc)
    compute_boundaries.assert_called_once_with(session, str(run.id))
    session.flush.assert_called_once()
