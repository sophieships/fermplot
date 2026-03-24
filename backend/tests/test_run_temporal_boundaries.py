"""Tests for run temporal boundary derivation."""

from datetime import datetime, timezone
from types import SimpleNamespace

from app.services.run_temporal_boundaries import derive_run_temporal_boundaries


def test_derive_run_temporal_boundaries_prefers_absolute_timestamps():
    """Absolute measurement timestamps should define run boundaries directly."""
    measurements = [
        SimpleNamespace(
            ts_utc=datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc),
            time_hours=5.0,
        ),
        SimpleNamespace(
            ts_utc=datetime(2025, 1, 1, 8, 0, tzinfo=timezone.utc),
            time_hours=0.0,
        ),
    ]

    result = derive_run_temporal_boundaries(
        measurements,
        datetime(2025, 1, 1, 7, 0, tzinfo=timezone.utc),
    )

    assert result.source == "absolute"
    assert result.start_ts_utc == datetime(2025, 1, 1, 8, 0, tzinfo=timezone.utc)
    assert result.end_ts_utc == datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc)


def test_derive_run_temporal_boundaries_falls_back_to_relative_offsets():
    """Relative-only measurements should anchor to upload time."""
    upload_anchor = datetime(2025, 1, 1, 12, 0, tzinfo=timezone.utc)
    measurements = [
        SimpleNamespace(ts_utc=None, time_hours=6.0),
        SimpleNamespace(ts_utc=None, time_hours=1.5),
    ]

    result = derive_run_temporal_boundaries(measurements, upload_anchor)

    assert result.source == "relative"
    assert result.start_ts_utc == datetime(2025, 1, 1, 13, 30, tzinfo=timezone.utc)
    assert result.end_ts_utc == datetime(2025, 1, 1, 18, 0, tzinfo=timezone.utc)


def test_derive_run_temporal_boundaries_logs_empty_run_warning():
    """Runs without usable measurements should stay NULL and warn."""
    messages: list[str] = []

    class _FakeLogger:
        disabled = False

        def isEnabledFor(self, level) -> bool:
            return True

        def warning(self, message: str, *args) -> None:
            messages.append(message % args)

    result = derive_run_temporal_boundaries(
        [],
        None,
        run_id="run-123",
        log=_FakeLogger(),
    )

    assert result.source is None
    assert result.start_ts_utc is None
    assert result.end_ts_utc is None
    assert len(messages) == 1
    assert "run-123" in messages[0]
    assert "leaving temporal boundaries NULL" in messages[0]
