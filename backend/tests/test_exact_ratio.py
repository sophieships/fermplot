"""Tests for the exact ratio mapping shared by the units API, model, and conversion."""

from fractions import Fraction

import pytest

from app.core.exact_ratio import (
    parse_ratio,
    ratio_from_columns,
    ratio_to_columns,
)

BIGINT_MAX = 9223372036854775807


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("5/9", Fraction(5, 9)),
        ("-160/9", Fraction(-160, 9)),
        ("10/20", Fraction(1, 2)),
        ("0.001", Fraction(1, 1000)),
        ("1e-3", Fraction(1, 1000)),
        (" 2 ", Fraction(2)),
        (3, Fraction(3)),
        (0.1, Fraction(1, 10)),
        (1e-05, Fraction(1, 100000)),
        (-17.777778, Fraction(-8888889, 500000)),
        (Fraction(7, 3), Fraction(7, 3)),
    ],
)
def test_parse_ratio_reads_text_and_numbers_exactly(value, expected):
    assert parse_ratio(value) == expected


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("abc", "not a ratio"),
        ("1/0", "not a ratio"),
        ("1/2/3", "not a ratio"),
        (float("nan"), "finite"),
        (float("inf"), "finite"),
        (True, "boolean"),
    ],
)
def test_parse_ratio_rejects_unusable_input(value, reason):
    with pytest.raises(ValueError, match=reason):
        parse_ratio(value)


def test_ratio_columns_round_trip_in_lowest_terms():
    assert ratio_to_columns(Fraction(10, 20)) == (1, 2)
    assert ratio_to_columns(Fraction(-160, 9)) == (-160, 9)
    assert ratio_to_columns(None) == (None, None)
    assert ratio_from_columns(-160, 9) == Fraction(-160, 9)
    assert ratio_from_columns(None, None) is None


def test_ratio_columns_reject_bigint_overflow_and_half_pairs():
    with pytest.raises(ValueError, match="does not fit in bigint"):
        ratio_to_columns(Fraction(1, BIGINT_MAX + 1))
    with pytest.raises(ValueError, match="does not fit in bigint"):
        ratio_to_columns(Fraction(BIGINT_MAX + 1))
    assert ratio_to_columns(Fraction(BIGINT_MAX)) == (BIGINT_MAX, 1)
    with pytest.raises(ValueError, match="set together"):
        ratio_from_columns(5, None)
