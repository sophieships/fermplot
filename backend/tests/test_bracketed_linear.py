"""Shared interpolation at exact readings and inside valid brackets."""

import numpy as np
import pytest

from app.services.bracketed_linear import BracketedArray, BracketedLinear


def test_outside_observations_and_inside_a_long_gap():
    trace = BracketedLinear.build([0, 1, 2, 7, 8], [0, 2, 4, 14, 16])
    assert [trace.at(hour) for hour in (-1, 0, 1.5, 4, 7, 9)] == [None, 0, 3, None, 14, None]
    assert trace.interval(2, 7) is None


def test_duplicate_values_at_a_time_must_agree():
    trace = BracketedLinear.build([0, 1, 1, 3, 3, 4], [0, 2, 2, 6, 7, 8])
    assert [trace.at(hour) for hour in (0.5, 1, 2, 3, 3.5, 4)] == [1, 2, None, None, None, 8]


@pytest.mark.parametrize("capped", [True, False])
def test_unavailable_reading_breaks_both_brackets(capped):
    trace = BracketedLinear.build([0, 1, 2], [2, None, 4], capped=capped)
    assert [trace.at(hour) for hour in (0, 0.5, 1, 1.5, 2)] == [2, None, None, None, 4]
    assert trace.interval(0, 2) is None


def test_assay_brackets_have_no_cadence_cap():
    trace = BracketedLinear.build([0, 1, 2, 7, 8], [0, 2, 4, 14, 16], capped=False)
    assert trace.at(4) == 8


@pytest.mark.parametrize(("capped", "at_seven"), [(True, np.nan), (False, 14.0)])
def test_array_brackets_respect_gaps_unavailable_values_and_duplicates(capped, at_seven):
    trace = BracketedArray.build(
        np.array([10, 0, 1, 1, 2, 2, 3, 4, 9], dtype=float),
        np.array([20, 0, 2, 2, 4, 5, np.nan, 8, 18]),
        capped=capped,
    )
    grid = np.array([-1, 0, 0.5, 1, 1.5, 2, 3, 3.5, 4, 7, 9, 9.5, 10, 11])
    np.testing.assert_allclose(
        trace.at(grid),
        [np.nan, 0, 1, 2, np.nan, np.nan, np.nan, np.nan, 8, at_seven, 18, 19, 20, np.nan],
    )
