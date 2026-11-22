"""An assay sample's hours must agree with its timestamp on the run origin (#1348)."""

from datetime import UTC, datetime

import pytest

from app.services.assay_csv import ResolvedSampleMetadata
from app.services.assay_samples import AssaySampleRefused, refuse_inconsistent_sample_time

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
    ("hours", "timestamp", "origin"),
    [
        (5.0009, FIVE, ORIGIN),
        (5.001, FIVE, ORIGIN),
        (7.0, None, ORIGIN),
        (None, FIVE, ORIGIN),
        (2.0, FIVE, None),
    ],
)
def test_a_sample_without_both_times_an_origin_or_a_disagreement_passes(hours, timestamp, origin):
    refuse_inconsistent_sample_time(2, _sample(hours, timestamp), origin)


def test_hours_more_than_the_tolerance_from_the_timestamp_are_refused():
    with pytest.raises(AssaySampleRefused, match="Row 6: ") as refused:
        refuse_inconsistent_sample_time(6, _sample(5.002, FIVE), ORIGIN)

    assert refused.value.code == "time_inconsistent"
    assert refused.value.context == {
        "row": 6,
        "column": "sample_time_hours",
        "value": 5.002,
        "sample_code": "S1",
        "sample_timestamp": "2026-07-01T05:00:00+00:00",
        "timestamp_hours": 5.0,
    }
