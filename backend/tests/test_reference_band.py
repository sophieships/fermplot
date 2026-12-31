from uuid import uuid4

import numpy as np
import pytest

from app.schemas.run_comparison_treatments import TreatmentPanel
from app.services.bracketed_linear import BracketedArray
from app.services.reference_band import reference_band

pytestmark = pytest.mark.reference


def _trace(hours, values):
    return BracketedArray.build(
        np.array(hours, dtype=float), np.array(values, dtype=float), capped=True
    )


def _band(target, references, *, assay=False, hold=False):
    panel = TreatmentPanel(
        metric_code="glucose",
        metric_id=uuid4(),
        metric_version=1,
        unit_id=None,
        unit_symbol="g/L",
        method=None,
        basis=None,
        source_kind="assay" if assay else "timeseries",
        frame="run_relative",
    )
    return reference_band(
        panel, uuid4(), target, {uuid4(): trace for trace in references}, {}, hold=hold
    )


def test_offline_growth_between_samples_is_not_an_observed_departure():
    result = _band(_trace([12, 24], [3, 12]), [_trace([0, 24], [1, 9])] * 3, assay=True)
    assert result.outside_count == 1
    assert [(row.hours, row.difference) for row in result.differences] == [(24, 3)]
    [estimate] = result.between
    assert estimate.hours == 12 and set(estimate.brackets.values()) == {(0, 24)}
    assert [(12, 3), (24, 12)] in result.observed.values()


def test_interpolated_edge_roundoff_and_held_feed_rate():
    target = _trace([2], [0.1])
    references = [_trace([0, 3], [0, 0.15])] * 3
    assert _band(target, references).differences == []
    held = _band(target, references, hold=True)
    assert held.median == [0, 0, 0.15]
    assert held.differences[0].difference == 0.1


def test_falling_edge_uses_the_scale_of_the_interpolation_inputs():
    reference = _trace([0, 10], [10, 0])
    band = _band(_trace([9.9], [0.1]), [reference] * 3)
    assert band.outside_count == 0 and band.differences == []


def test_disjoint_breaks_leave_only_two_continuous_references():
    full = _trace([0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [2] * 10)
    missing = _trace([0, 2, 3, 4, 9], [2, 2, np.nan, 2, 2])
    gap = _trace([0, 1, 2, 3, 9], [2] * 5)
    band = _band(full, [full, full, missing, gap])
    assert band.n[3:5] == [3, 3]
    assert 3 in band.gaps["band"]


def test_dense_series_counts_all_native_departures_and_retains_the_largest_off_grid():
    times = np.arange(43201) / 360
    target = np.full(len(times), 5.0)
    target[257] = 12
    reference = _trace(times, np.full(len(times), 4.0))
    band = _band(_trace(times, target), [reference] * 3)
    assert len(band.hours) <= 1000 and band.outside_count == 43201
    assert len(band.differences) == 25
    assert band.differences[0].difference == 8
    assert band.target[band.hours.index(257 / 360)] == 12
