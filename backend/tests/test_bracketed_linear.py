"""Shared interpolation at exact readings and inside valid brackets."""

import pytest

from app.services.bracketed_linear import BracketedLinear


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
