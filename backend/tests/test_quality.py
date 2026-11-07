"""Unit tests for shared quality and validation-flag helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.quality import (
    DEFAULT_QUALITY_FILTER,
    build_validation_flag,
    classify_reading,
    normalize_quality_filter,
    parse_quality_filter,
    quality_matches_filter,
    validate_quality_value,
    validate_validation_flag,
    validate_validation_flags,
)


DEFAULT_READ_TABLE = json.loads(
    (
        Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/quality-default-read.json"
    ).read_text()
)


@pytest.mark.parametrize("row", DEFAULT_READ_TABLE, ids=lambda row: row["quality"])
def test_default_read_holds_the_qualities_the_shared_table_lists(row):
    default = normalize_quality_filter(None, default=DEFAULT_QUALITY_FILTER)

    assert quality_matches_filter(row["quality"], default) is row["in_default_read"]


def test_shared_quality_table_is_in_canonical_order():
    qualities = [row["quality"] for row in DEFAULT_READ_TABLE]
    in_default = [row["quality"] for row in DEFAULT_READ_TABLE if row["in_default_read"]]

    assert normalize_quality_filter(qualities) == tuple(qualities)
    assert normalize_quality_filter(None, default=DEFAULT_QUALITY_FILTER) == tuple(in_default)


def _flag(**overrides) -> dict:
    flag = {
        "rule": "above_range",
        "severity": "warn",
        "message": "Value exceeds the configured maximum",
        "params": {"value": 100.0, "max": 50.0},
    }
    flag.update(overrides)
    return flag




@pytest.mark.parametrize("value", ["good", "suspect", "bad"])
def test_validate_quality_value_accepts_vocabulary(value):
    assert validate_quality_value(value) == value


def test_validate_quality_value_rejects_none():
    with pytest.raises(ValueError, match="quality must not be None"):
        validate_quality_value(None)


def test_validate_quality_value_rejects_unknown_value():
    with pytest.raises(ValueError, match="quality must be one of"):
        validate_quality_value("questionable")




def test_build_validation_flag_returns_contract_shape():
    flag = build_validation_flag(
        rule="above_range",
        severity="warn",
        message="exceeded",
        params={"max": 50.0},
    )

    assert flag == {
        "rule": "above_range",
        "severity": "warn",
        "message": "exceeded",
        "params": {"max": 50.0},
    }


def test_build_validation_flag_defaults_params_to_empty_dict():
    flag = build_validation_flag(rule="below_range", severity="info", message="low")

    assert flag["params"] == {}


def test_validate_validation_flag_accepts_well_formed_flag():
    result = validate_validation_flag(_flag())

    assert result == {
        "rule": "above_range",
        "severity": "warn",
        "message": "Value exceeds the configured maximum",
        "params": {"value": 100.0, "max": 50.0},
    }


def test_validate_validation_flag_rejects_missing_keys():
    flag = _flag()
    del flag["params"]

    with pytest.raises(ValueError, match="missing keys: params"):
        validate_validation_flag(flag)


def test_validate_validation_flag_rejects_extra_keys():
    with pytest.raises(ValueError, match="unexpected keys: extra"):
        validate_validation_flag(_flag(extra="nope"))


def test_validate_validation_flag_rejects_blank_rule():
    with pytest.raises(ValueError, match="rule must be a non-empty string"):
        validate_validation_flag(_flag(rule="   "))


def test_validate_validation_flag_rejects_unknown_severity():
    with pytest.raises(ValueError, match="severity must be one of"):
        validate_validation_flag(_flag(severity="warning"))


def test_validate_validation_flag_rejects_blank_message():
    with pytest.raises(ValueError, match="message must be a non-empty string"):
        validate_validation_flag(_flag(message=""))


def test_validate_validation_flag_rejects_non_dict_params():
    with pytest.raises(ValueError, match="params must be an object"):
        validate_validation_flag(_flag(params=["not", "a", "dict"]))




def test_validate_validation_flags_passes_through_none():
    assert validate_validation_flags(None) is None


def test_validate_validation_flags_validates_each_entry():
    assert validate_validation_flags([_flag()]) == [_flag()]


def test_validate_validation_flags_rejects_string_payload():
    with pytest.raises(ValueError, match="must be a list of"):
        validate_validation_flags("above_range")




def test_parse_quality_filter_passes_through_none():
    assert parse_quality_filter(None) is None


def test_parse_quality_filter_parses_multi_value_filter():
    assert parse_quality_filter("good,suspect") == ("good", "suspect")


def test_parse_quality_filter_normalizes_to_vocabulary_order():
    assert parse_quality_filter("bad,good") == ("good", "bad")


def test_parse_quality_filter_strips_whitespace_and_dedupes():
    assert parse_quality_filter(" good , good , suspect ") == ("good", "suspect")


def test_parse_quality_filter_rejects_empty_string():
    with pytest.raises(ValueError, match="at least one of good, suspect, bad"):
        parse_quality_filter("")


def test_parse_quality_filter_rejects_only_separators():
    with pytest.raises(ValueError, match="at least one of good, suspect, bad"):
        parse_quality_filter(" , , ")


def test_parse_quality_filter_rejects_invalid_token():
    with pytest.raises(ValueError, match="quality must be one of"):
        parse_quality_filter("good,bogus")




def test_normalize_quality_filter_returns_none_without_default():
    assert normalize_quality_filter(None) is None


def test_normalize_quality_filter_applies_default_when_absent():
    assert normalize_quality_filter(None, default=["suspect", "good"]) == ("good", "suspect")


def test_normalize_quality_filter_orders_and_dedupes():
    assert normalize_quality_filter(["bad", "good", "good"]) == ("good", "bad")


def test_normalize_quality_filter_rejects_empty_sequence():
    with pytest.raises(ValueError, match="at least one of good, suspect, bad"):
        normalize_quality_filter([])


def test_normalize_quality_filter_rejects_invalid_value():
    with pytest.raises(ValueError, match="quality must be one of"):
        normalize_quality_filter(["good", "bogus"])




def test_quality_matches_filter_allows_all_when_filter_is_none():
    assert quality_matches_filter("bad", None) is True
    assert quality_matches_filter(None, None) is True


def test_quality_matches_filter_includes_member_of_filter():
    assert quality_matches_filter("suspect", ("good", "suspect")) is True


def test_quality_matches_filter_excludes_non_member():
    assert quality_matches_filter("bad", ("good", "suspect")) is False


def test_quality_matches_filter_excludes_none_when_filter_present():
    assert quality_matches_filter(None, ("good",)) is False


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "missing"),
        (float("nan"), "missing"),
        (float("inf"), "nonfinite"),
        (float("-inf"), "nonfinite"),
        (0.0, "finite"),
        (12.5, "finite"),
    ],
)
def test_classify_reading(value, expected):
    assert classify_reading(value) == expected
