"""Tests for backfill_temporal_boundaries script helpers."""

from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

from app.models.domain import Run
from scripts.backfill_temporal_boundaries import backfill_run_temporal_boundaries


def test_backfill_temporal_boundaries_is_idempotent():
    """Backfill should skip runs that already have populated boundaries."""
    run = Run(name="Run 1")
    run.id = uuid4()

    measurement_query = MagicMock()
    measurement_query.filter.return_value = measurement_query
    measurement_query.all.return_value = [
        MagicMock(
            ts_utc=datetime(2025, 1, 1, 8, 0, tzinfo=timezone.utc),
            time_hours=0.0,
        ),
        MagicMock(
            ts_utc=datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc),
            time_hours=2.0,
        ),
    ]

    data_source_query = MagicMock()
    data_source_query.filter.return_value = data_source_query
    data_source_query.order_by.return_value = data_source_query
    data_source_query.first.return_value = (
        datetime(2025, 1, 1, 7, 0, tzinfo=timezone.utc),
    )

    session = MagicMock()
    session.query.side_effect = [measurement_query, data_source_query]

    updated = backfill_run_temporal_boundaries(session, run, dry_run=False)

    assert updated is True
    assert run.run_start_ts_utc == datetime(2025, 1, 1, 8, 0, tzinfo=timezone.utc)
    assert run.run_end_ts_utc == datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc)
    session.flush.assert_called_once()

    session.query.reset_mock()
    session.flush.reset_mock()

    updated_again = backfill_run_temporal_boundaries(session, run, dry_run=False)

    assert updated_again is False
    session.query.assert_not_called()
    session.flush.assert_not_called()
