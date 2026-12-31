import numpy as np
import pytest

from app.services.channel_summaries import summarize_readings


@pytest.mark.reference
def test_summary_labels_use_native_hours_before_reduction_and_earliest_extremum():
    summary = summarize_readings(np.array([48.0, 4.0, 7.0, 11.0]), np.array([3.346, 2.0, 7.0, 7.0]))
    assert summary is not None
    assert (summary.last, summary.last_hours) == (3.346, 48)
    assert (summary.max, summary.max_hours) == (7, 7)
    assert (summary.min, summary.min_hours) == (2, 4)
    assert (summary.first_hours, summary.last_hours) == (4, 48)
