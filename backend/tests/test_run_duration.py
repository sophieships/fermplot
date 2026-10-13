"""How a run list reports elapsed time when the export carried no wall clock."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.api.endpoints.runs import (
    _duration_from_timestamps,
    _measured_durations,
    _run_summary_from_model,
)


class TestDurationFromTimestamps:
    def test_reports_the_span_between_absolute_timestamps(self):
        start = datetime(2026, 8, 1, 6, 0, tzinfo=timezone.utc)
        assert _duration_from_timestamps(start, start + timedelta(hours=36, minutes=30)) == 36.5

    def test_has_no_answer_without_both_ends(self):
        moment = datetime(2026, 8, 1, tzinfo=timezone.utc)
        assert _duration_from_timestamps(None, moment) is None
        assert _duration_from_timestamps(moment, None) is None
        assert _duration_from_timestamps(None, None) is None

    def test_discards_a_negative_span_rather_than_showing_it(self):
        end = datetime(2026, 8, 1, tzinfo=timezone.utc)
        assert _duration_from_timestamps(end + timedelta(hours=3), end) is None

    def test_a_run_that_starts_and_ends_together_lasted_no_time(self):
        moment = datetime(2026, 8, 1, tzinfo=timezone.utc)
        assert _duration_from_timestamps(moment, moment) == 0


def _grouped_extent_db(rows):
    """A db whose grouped min/max over measurements yields `rows`."""
    db = MagicMock()
    query = db.query.return_value
    query.filter.return_value.filter.return_value.group_by.return_value.all.return_value = rows
    return db


class TestMeasuredDurations:
    @pytest.fixture
    def actor(self, principal_factory):
        return principal_factory("viewer")

    def test_reads_the_extent_of_the_relative_time_axis(self, actor):
        run_id = uuid4()
        durations = _measured_durations(_grouped_extent_db([(run_id, 0.0, 42.5)]), actor, [run_id])

        assert durations == {str(run_id): 42.5}

    def test_measures_from_the_first_reading_not_from_zero(self, actor):
        run_id = uuid4()
        durations = _measured_durations(_grouped_extent_db([(run_id, 6.0, 30.0)]), actor, [run_id])

        assert durations == {str(run_id): 24.0}

    def test_omits_a_run_whose_readings_share_one_instant(self, actor):
        run_id = uuid4()
        assert _measured_durations(_grouped_extent_db([(run_id, 5.0, 5.0)]), actor, [run_id]) == {}

    def test_omits_a_run_with_no_extent_to_report(self, actor):
        run_id = uuid4()
        assert (
            _measured_durations(_grouped_extent_db([(run_id, None, None)]), actor, [run_id]) == {}
        )

    def test_asks_nothing_of_the_database_for_an_empty_page(self):
        db = MagicMock()

        assert _measured_durations(db, MagicMock(), []) == {}
        db.query.assert_not_called()


class TestRunSummaryDuration:
    def _run(self, **overrides):
        run = MagicMock()
        run.id = uuid4()
        run.name = "Fed-batch 12"
        run.status = "completed"
        run.data_revision = 0
        run.timezone = "UTC"
        run.experiment_id = None
        run.created_at = datetime(2026, 8, 1, tzinfo=timezone.utc)
        run.run_metadata = {}
        run.origin_ts_utc = overrides.get("origin_ts_utc")
        run.origin_kind = overrides.get("origin_kind")
        run.run_start_ts_utc = overrides.get("run_start_ts_utc")
        run.run_end_ts_utc = overrides.get("run_end_ts_utc")
        return run

    def test_carries_the_timestamp_span_onto_the_summary(self):
        start = datetime(2026, 8, 1, tzinfo=timezone.utc)
        summary = _run_summary_from_model(
            self._run(run_start_ts_utc=start, run_end_ts_utc=start + timedelta(hours=12))
        )

        assert summary.duration_hours == 12.0

    def test_leaves_the_duration_unknown_without_timestamps(self):
        assert _run_summary_from_model(self._run()).duration_hours is None
