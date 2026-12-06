"""The hours an assay sample stores on the run origin (#1348)."""

from datetime import UTC, datetime

import pytest

from app.services.assay_sample_metadata import ResolvedSampleMetadata
from app.services.assay_samples import AssaySampleRefused, assay_sample_hours

ORIGIN = datetime(2026, 7, 1, tzinfo=UTC)
FIVE = datetime(2026, 7, 1, 5, tzinfo=UTC)


def _sample(hours: float | None, timestamp: datetime | None) -> ResolvedSampleMetadata:
    return ResolvedSampleMetadata(
        sample_code="S1",
        sample_name=None,
        sample_time_hours=hours,
        sample_ts_utc=timestamp,
        sample_ts_raw="2026-07-01T05:00:00Z" if timestamp is not None else None,
        timestamp_timezone=None,
        source_offset=None,
        phase_label=None,
    )


@pytest.mark.parametrize(
    ("hours", "timestamp", "origin", "declared", "stored"),
    [
        (5.0009, FIVE, ORIGIN, True, 5.0),
        (5.001, FIVE, ORIGIN, True, 5.0),
        (None, FIVE, ORIGIN, True, 5.0),
        (7.0, None, ORIGIN, True, 7.0),
        (2.0, FIVE, None, False, 2.0),
        (2.0, FIVE, ORIGIN, False, 5.0),
    ],
)
def test_a_timestamped_sample_on_an_origin_stores_the_hours_of_its_timestamp(
    hours, timestamp, origin, declared, stored
):
    placed = assay_sample_hours(2, _sample(hours, timestamp), origin, origin_declared=declared)

    assert placed == stored


def test_hours_more_than_the_tolerance_from_the_timestamp_are_refused_on_a_declared_origin():
    with pytest.raises(AssaySampleRefused, match="Row 6: ") as refused:
        assay_sample_hours(6, _sample(5.002, FIVE), ORIGIN, origin_declared=True)

    assert refused.value.code == "time_inconsistent"
    assert refused.value.context == {
        "row": 6,
        "column": "sample_time_hours",
        "value": 5.002,
        "sample_code": "S1",
        "sample_timestamp": "2026-07-01T05:00:00+00:00",
        "timestamp_hours": 5.0,
    }
