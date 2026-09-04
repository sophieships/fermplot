"""Tests for backfill_temporal_boundaries script helpers."""

from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

from app.models.domain import Run
from scripts.backfill_temporal_boundaries import backfill_run_temporal_boundaries


def test_backfill_temporal_boundaries_is_idempotent():
    run = Run(name="Run 1")
    run.id = uuid4()
    run.origin_ts_utc = datetime(2025, 1, 1, 7, 0, tzinfo=timezone.utc)
    run.origin_kind = "derived"

    session = MagicMock()
    session.execute.return_value.scalar_one.return_value = datetime(
        2025, 1, 1, 10, 0, tzinfo=timezone.utc
    )

    updated = backfill_run_temporal_boundaries(session, run, dry_run=False)

    assert updated is True
    assert run.run_start_ts_utc == datetime(2025, 1, 1, 7, 0, tzinfo=timezone.utc)
    assert run.run_end_ts_utc == datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc)
    session.flush.assert_called_once()

    session.execute.reset_mock()
    session.flush.reset_mock()

    updated_again = backfill_run_temporal_boundaries(session, run, dry_run=False)

    assert updated_again is False
    session.execute.assert_called_once()
    session.flush.assert_not_called()
