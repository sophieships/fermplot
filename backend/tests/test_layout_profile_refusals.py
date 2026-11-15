"""One file per executor rule: each refuses whole, naming its rule and the cell at fault."""

import pytest

from app.core.layout_profile import executor
from app.core.layout_profile.container import MAX_BYTES, MAX_LINE_CHARS
from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import MAX_COLUMNS
from tests.layout_profile_fixtures import (
    HOURS,
    SERIES_KEY,
    TAG,
    profile,
    readings,
    stress_bytes,
    timestamp,
    value,
)

TIDY = profile(["Time (h)", "T"], [HOURS, value()])
VESSEL = ["Time (h)", "Vessel", "T"]
UNREAD = {"role": "unread", "reason": "text"}
STAMP = profile(["timestamp", "T"], [timestamp(), value()])
LONG = ["timestamp", "tag", "value"]
LONG_PROFILE = profile(LONG, [timestamp(), TAG, value()], shape="long", units="none")
BERLIN = "Europe/Berlin"


def _refusal(data, layout, timezone=None):
    result = execute(data, layout, timezone=timezone)
    assert not result["success"]
    assert result["raw_records"] == []
    return result["error_code"], result["error_context"]


CELL_CASES = [
    (b"Time (h),T\n0,1\n1,abc\n", TIDY, None, "value_not_numeric", 3, "T", "abc"),
    (b"Time (h),T\n0,inf\n", TIDY, None, "non_finite_value", 2, "T", "inf"),
    (b"Time (h),T\n0,1\nx,2\n", TIDY, None, "time_not_numeric", 3, "Time (h)", "x"),
    (b"Time (h),T\nnan,\n,2\n", TIDY, None, "time_missing", 3, "Time (h)", ""),
    (b"Time (h),T\n0,1\n2,2\n1,3\n", TIDY, None, "clock_restart", 4, "Time (h)", "1"),
    (
        b"Time (h),Vessel,T\n0,A,1\n1,B,2\n",
        profile(VESSEL, [HOURS, {"role": "identifier"}, value()]),
        None,
        "layout_identifier_changed",
        3,
        "Vessel",
        "B",
    ),
    (
        b"Time (h),Vessel,T\n0,V1,1\n0,V2,2\n",
        profile(VESSEL, [HOURS, SERIES_KEY, value()]),
        None,
        "layout_several_series",
        3,
        "Vessel",
        "V2",
    ),
    (
        b"Time (h),Vessel,T\n0,V1,1\n1,,2\n",
        profile(VESSEL, [HOURS, SERIES_KEY, value()], series="V1"),
        None,
        "layout_series_key_missing",
        3,
        "Vessel",
        "",
    ),
    (
        b"timestamp,T\n01/11/2026 13:00:00,1\n",
        STAMP,
        BERLIN,
        "timestamp_locale_ambiguous",
        2,
        "timestamp",
        "01/11/2026 13:00:00",
    ),
    (
        b"timestamp,T\n2026/11/01 13:00:00,1\n",
        STAMP,
        BERLIN,
        "timestamp_format_invalid",
        2,
        "timestamp",
        "2026/11/01 13:00:00",
    ),
    (
        b"timestamp,T\n2026-02-30 13:00:00,1\n",
        STAMP,
        BERLIN,
        "timestamp_format_invalid",
        2,
        "timestamp",
        "2026-02-30 13:00:00",
    ),
    (
        b"timestamp,T\n2026-11-01 13:00:00,1\n",
        STAMP,
        None,
        "timestamp_timezone_required",
        2,
        "timestamp",
        "2026-11-01 13:00:00",
    ),
    (
        b"timestamp,T\n2026-03-29 02:30:00,1\n",
        STAMP,
        BERLIN,
        "timestamp_nonexistent_local_time",
        2,
        "timestamp",
        "2026-03-29 02:30:00",
    ),
    (
        b"timestamp,T\n2026-10-25 02:30:00,1\n",
        STAMP,
        BERLIN,
        "timestamp_ambiguous_local_time",
        2,
        "timestamp",
        "2026-10-25 02:30:00",
    ),
    (
        b"timestamp,tag,value\n2026-11-01T13:00:00Z, ,1\n",
        LONG_PROFILE,
        None,
        "layout_tag_missing",
        2,
        "tag",
        " ",
    ),
    (
        b"Time (h),tag,value,unit\n0,T,1,degC\n1,T,2,K\n",
        profile(
            ["Time (h)", "tag", "value", "unit"],
            [HOURS, TAG, value(), {"role": "unit"}],
            shape="long",
            units="none",
        ),
        None,
        "layout_unit_changed",
        3,
        "unit",
        "K",
    ),
]


@pytest.mark.parametrize(
    ("data", "layout", "timezone", "code", "row", "column", "text"), CELL_CASES
)
def test_a_cell_that_breaks_a_rule_refuses_the_file_and_names_the_cell(
    data, layout, timezone, code, row, column, text
):
    refused_code, context = _refusal(data, layout, timezone)

    assert refused_code == code
    assert (context["row"], context["column"], context["value"]) == (row, column, text)


def test_a_restart_names_the_earlier_row():
    _, context = _refusal(b"Time (h),T\n0,1\n2,2\n1,3\n", TIDY)

    assert (context["previous_row"], context["previous_value"]) == (3, "2")


def test_a_repeated_relative_time_is_not_a_restart():
    result = execute(b"Time (h),T\n1,1\n1,2\n", TIDY, timezone=None)

    assert [r[3] for r in readings(result)] == [1.0, 1.0]


def test_a_repeated_instant_in_one_channel_refuses_the_file():
    code, context = _refusal(
        b"timestamp,T\n2026-11-01T13:00:00Z,1\n2026-11-01T13:00:00Z,2\n", STAMP
    )

    assert code == "duplicate_timestamp"
    assert context["row_indexes"] == [1, 2]


def test_a_restart_a_series_key_explains_reads_each_series():
    data = b"Time (h),Vessel,T\n0,A,1\n1,A,2\n0,B,3\n1,B,4\n"

    unexplained, _ = _refusal(data, profile(VESSEL, [HOURS, UNREAD, value()]))
    selected = execute(
        data, profile(VESSEL, [HOURS, SERIES_KEY, value()], series="B"), timezone=None
    )

    assert unexplained == "clock_restart"
    assert [(r[0], r[5]) for r in readings(selected)] == [(3, 3.0), (4, 4.0)]


def test_a_selected_series_absent_from_the_file_refuses_it():
    layout = profile(
        ["Time (h)", "Vessel", "Temperature (°C)"], [HOURS, SERIES_KEY, value()], series="V3"
    )

    code, context = _refusal(stress_bytes("several_vessels_relative.csv"), layout)

    assert code == "layout_series_not_found"
    assert context["values"] == ["V1", "V2"]


def test_a_long_table_keeps_one_clock_per_tag():
    grouped = b"timestamp,tag,value\n2026-11-01T13:00:00Z,A,1\n2026-11-01T14:00:00Z,A,2\n2026-11-01T13:00:00Z,B,3\n"
    restarted = grouped + b"2026-11-01T12:00:00Z,B,4\n"

    code, context = _refusal(restarted, LONG_PROFILE)

    assert len(execute(grouped, LONG_PROFILE, timezone=None)["raw_records"]) == 3
    assert (code, context["row"], context["tag"]) == ("clock_restart", 5, "B")


@pytest.mark.parametrize(
    ("data", "layout", "failure", "row"),
    [
        (b"Time (h),T\n0,1,2\n", TIDY, "field_count", 2),
        (b"Time (h),T\n0\n", TIDY, "field_count", 2),
        (b'Time (h),T\n0,"1"x\n', TIDY, "tokenize", 2),
        (b'Time (h),T\n0,"1\n2"\n', TIDY, "line_break_in_field", 2),
        (b"Time (h),T\n0,\xff\n", TIDY, "decode", None),
        (
            b"T\x00,\x00",
            profile(["Time (h)", "T"], [HOURS, value()], encoding="utf-16"),
            "decode",
            None,
        ),
    ],
)
def test_a_file_that_does_not_tokenize_in_full_is_csv_parse_invalid(data, layout, failure, row):
    code, context = _refusal(data, layout)

    assert (code, context["failure"], context.get("row")) == ("csv_parse_invalid", failure, row)


def test_a_file_without_the_declared_header_refuses():
    code, context = _refusal(
        stress_bytes("control_tidy.csv"), profile(["Time (h)", "Temp"], [HOURS, value()])
    )

    assert (code, context["rows_searched"]) == ("layout_header_not_found", 3)


def test_a_header_cell_the_profile_does_not_name_refuses_the_file():
    find = ["Time (h)", "pO2", "DO.PV", "STIRR [rpm]", "Temp.PV [°C]"]
    layout = profile(find, [HOURS, value(), value(), value(), value()])

    code, context = _refusal(stress_bytes("vendor_headers.csv"), layout)

    assert (code, context["column_position"], context["value"]) == (
        "layout_header_cell_unnamed",
        5,
        "pH.Value",
    )


@pytest.mark.parametrize(
    ("data", "bound"),
    [
        (b"x" * (MAX_BYTES + 1), "bytes"),
        (b"Time (h),T\n" + b"1" * (MAX_LINE_CHARS + 1) + b"\n", "line_chars"),
        (b"Time (h),T\n" + b"," * MAX_COLUMNS + b"\n", "columns"),
    ],
)
def test_a_file_past_a_bound_refuses(data, bound):
    code, context = _refusal(data, TIDY)

    assert (code, context["bound"]) == ("layout_bound_exceeded", bound)


def test_a_file_past_the_record_ceiling_refuses(monkeypatch):
    monkeypatch.setattr(executor, "MAX_RECORDS", 1)

    code, context = _refusal(b"Time (h),T\n0,1\n1,2\n", TIDY)

    assert (code, context["bound"], context["row"]) == ("layout_bound_exceeded", "records", 3)


def test_declared_missing_markers_read_as_missing():
    data = b"Time (h),T\n0,-999\n1,2\n"

    declared = execute(
        data, profile(["Time (h)", "T"], [HOURS, value()], missing=("-999",)), timezone=None
    )

    assert [r[5] for r in readings(execute(data, TIDY, timezone=None))] == [-999.0, 2.0]
    assert [r[5] for r in readings(declared)] == [2.0]


def test_a_decimal_point_under_a_declared_decimal_comma_is_not_a_number():
    layout = profile(["Time (h)", "T"], [HOURS, value()], decimal=",")

    code, context = _refusal(b'Time (h),T\n0,"1,5"\n1,2.5\n', layout)

    assert (code, context["row"], context["value"]) == ("value_not_numeric", 3, "2.5")


def test_blank_rows_are_counted_and_carry_nothing():
    result = execute(b"Time (h),T\n0,1\n\n,\n1,2\n", TIDY, timezone=None)

    assert [r[0] for r in readings(result)] == [1, 4]
    assert result["metadata"]["accounting"]["blank_rows"] == 2


def test_an_identifier_reports_its_one_value():
    layout = profile(VESSEL, [HOURS, {"role": "identifier"}, value()])

    result = execute(b"Time (h),Vessel,T\n0,B42,1\n1,,2\n", layout, timezone=None)

    assert result["metadata"]["identifiers"] == [
        {"column": "Vessel", "column_position": 1, "value": "B42"}
    ]
