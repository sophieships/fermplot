"""One file per executor rule: each refuses whole, naming its rule and the cell at fault."""

from datetime import UTC, datetime

import pytest

from app.core.layout_profile.container import MAX_BYTES, MAX_LINE_CHARS
from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import MAX_COLUMNS
from app.services.ingestion_failure_messages import safe_failure_message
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
PLAIN = profile(["t", "v"], [HOURS, value()], units="none")
HMS = profile(
    ["t", "v"], [{"role": "time", "time": {"kind": "elapsed_hms"}}, value()], units="none"
)
ISO = profile(["t", "v"], [timestamp(), value()], units="none")
LONG_UNITS = profile(
    ["t", "tag", "v", "unit"], [HOURS, TAG, value(), {"role": "unit"}], shape="long", units="none"
)


def _refusal(data, layout, timezone=None, **options):
    result = execute(data, layout, timezone=timezone, **options)
    assert not result["success"]
    assert result["raw_records"] == []
    return result["error_code"], result["error_context"]


CELL_CASES = [
    (b"Time (h),T\n0,1\n1,abc\n", TIDY, None, "value_not_numeric", 3, "T", "abc"),
    (b"Time (h),T\n0,1\n1,<0.1\n", TIDY, None, "value_not_numeric", 3, "T", "<0.1"),
    (b"Time (h),T\n0,inf\n", TIDY, None, "non_finite_value", 2, "T", "inf"),
    (b"Time (h),T\n0,1\nx,2\n", TIDY, None, "time_not_numeric", 3, "Time (h)", "x"),
    (b"Time (h),T\nnan,\n,2\n", TIDY, None, "time_missing", 3, "Time (h)", ""),
    (b"Time (h),T\n,NaN\n", TIDY, None, "time_missing", 2, "Time (h)", ""),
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


def test_a_timestamp_refusal_names_the_rule_the_cell_broke():
    layout = profile(["t", "v"], [timestamp("dd.mm.yyyy hh:mm:ss"), value()], units="none")

    _, context = _refusal(b"t,v\n2026-11-01 13:00:00,1\n", layout, BERLIN)

    assert context["rule"] == "does not match the declared format 'dd.mm.yyyy hh:mm:ss'"


def test_a_restart_names_the_earlier_row():
    _, context = _refusal(b"Time (h),T\n0,1\n2,2\n1,3\n", TIDY)

    assert (context["previous_row"], context["previous_value"]) == (3, "2")


def test_a_repeated_relative_time_is_not_a_restart():
    result = execute(b"Time (h),T\n1,1\n1,2\n", TIDY, timezone=None)

    assert [r[3] for r in readings(result)] == [1.0, 1.0]


def test_a_repeated_instant_in_one_channel_refuses_at_the_second_reading():
    code, context = _refusal(
        b"timestamp,T\n2026-11-01T13:00:00Z,1\n2026-11-01T13:00:00Z,2\n", STAMP
    )
    named = ("row", "row_index", "column", "column_position", "field", "value", "previous_row")

    assert code == "duplicate_timestamp"
    assert {key: context[key] for key in named} == {
        "row": 3,
        "row_index": 2,
        "column": "T",
        "column_position": 1,
        "field": "value",
        "value": "2",
        "previous_row": 2,
    }


def test_a_restart_a_series_key_explains_reads_each_series():
    data = b"Time (h),Vessel,T\n0,A,1\n1,A,2\n0,B,3\n1,B,4\n"

    unexplained, _ = _refusal(data, profile(VESSEL, [HOURS, UNREAD, value()]))
    selected = execute(
        data, profile(VESSEL, [HOURS, SERIES_KEY, value()], series="B"), timezone=None
    )

    assert unexplained == "clock_restart"
    assert [(r[0], r[5]) for r in readings(selected)] == [(3, 3.0), (4, 4.0)]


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
    ("data", "rows"),
    [
        (b"Time (h),T\n0,1\n\nTime (h),T\n0,2\n", [1, 4]),
        (b"Time (h),T\n0,1\nTime (h),T,note\n0,2\n Time (h) , T \n0,3\n", [1, 5]),
    ],
    ids=["twice", "beside_a_wider_header"],
)
def test_a_header_at_more_than_one_row_refuses_naming_the_rows(data, rows):
    code, context = _refusal(data, TIDY)

    assert (code, context["rows"], context["row_count"]) == (
        "layout_header_repeated",
        rows,
        len(rows),
    )


def test_a_units_row_that_repeats_the_header_is_read_as_the_units_row():
    layout = profile(["h", "pH"], [HOURS, value()], units="row_below_header")

    result = execute(b"h,pH\nh,pH\n0,7\n1,7.1\n", layout, timezone=None)

    assert [(r[0], r[5]) for r in readings(result)] == [(2, 7.0), (3, 7.1)]


def test_a_header_on_many_rows_names_the_first_rows_and_counts_them_all():
    code, context = _refusal(b"Time (h),T\n0,1\n" * 21, TIDY)

    assert (code, context["rows"], context["row_count"]) == (
        "layout_header_repeated",
        list(range(1, 41, 2)),
        21,
    )
    assert "39 and 1 more" in safe_failure_message(code, context)


@pytest.mark.parametrize(
    ("data", "bound"),
    [
        (b"x" * (MAX_BYTES + 1), "bytes"),
        (b"Time (h),T\n" + b"1" * (MAX_LINE_CHARS + 1) + b"\n", "line_chars"),
        (b"Time (h),T\n" + b"," * MAX_COLUMNS + b"\n", "columns"),
    ],
    ids=["bytes", "line_chars", "columns"],
)
def test_a_file_past_a_bound_refuses(data, bound):
    code, context = _refusal(data, TIDY)

    assert (code, context["bound"]) == ("layout_bound_exceeded", bound)


def test_a_file_past_the_record_ceiling_refuses():
    code, context = _refusal(b"Time (h),T\n0,1\n1,2\n", TIDY, max_records=1)

    assert (code, context["bound"], context["row"]) == ("layout_bound_exceeded", "records", 3)


def test_a_declared_numeric_marker_is_an_unavailable_reading():
    data = b"Time (h),T\n0,-999\n1,2\n"

    declared = execute(
        data, profile(["Time (h)", "T"], [HOURS, value()], missing=("-999",)), timezone=None
    )

    assert [r[5] for r in readings(execute(data, TIDY, timezone=None))] == [-999.0, 2.0]
    assert [r[5] for r in readings(declared)] == [None, 2.0]
    first = declared["raw_records"][0]
    assert (first["value_raw"], first["value_condition"]) == ("-999", "invalid_lexical")


def test_missing_words_keep_their_text_and_blank_cells_are_skipped():
    layout = profile(["Time (h)", "T"], [HOURS, value()], missing=("BAD",))

    result = execute(
        b"Time (h),T\n0,BAD\n1, bad \n2,NaN\n3,-NaN\n4, N/A \n5,\n6,  \n", layout, timezone=None
    )

    assert result["success"], result.get("error")
    assert [
        (r["time_hours"], r["value_numeric"], r["value_raw"], r["value_condition"])
        for r in result["raw_records"]
    ] == [
        (0.0, None, "BAD", "invalid_lexical"),
        (1.0, None, " bad ", "invalid_lexical"),
        (2.0, None, "NaN", "nan"),
        (3.0, None, "-NaN", "nan"),
        (4.0, None, " N/A ", "invalid_lexical"),
    ]


def test_a_decimal_point_under_a_declared_decimal_comma_is_not_a_number():
    layout = profile(["Time (h)", "T"], [HOURS, value()], decimal=",")

    code, context = _refusal(b'Time (h),T\n0,"1,5"\n1,2.5\n', layout)

    assert (code, context["row"], context["value"]) == ("value_not_numeric", 3, "2.5")


def test_blank_rows_are_counted_and_carry_nothing():
    result = execute(b"Time (h),T\n0,1\n\n,\n1,2\n", TIDY, timezone=None)

    assert [r[0] for r in readings(result)] == [1, 4]
    assert result["metadata"]["accounting"]["blank_rows"] == 2


@pytest.mark.parametrize(
    ("data", "code", "row"),
    [
        (b"t,tag,v,unit\n0,A,1,g/L\n2,A,,g/L\n1,A,2,g/L\n", "clock_restart", 4),
        (b"t,tag,v,unit\n0,A,1,g/L\n1,,,g/L\n", "layout_tag_missing", 3),
    ],
)
def test_a_long_row_without_a_value_still_keeps_its_tag_and_clock(data, code, row):
    refused_code, context = _refusal(data, LONG_UNITS)

    assert (refused_code, context["row"]) == (code, row)


def test_an_elapsed_time_too_large_for_hours_is_not_finite():
    days = profile(
        ["t", "v"],
        [{"role": "time", "time": {"kind": "elapsed", "unit": "d"}}, value()],
        units="none",
    )

    code, context = _refusal(b"t,v\n1e308,1\n", days)

    assert (code, context["field"], context["value"]) == ("non_finite_value", "time_hours", "1e308")


@pytest.mark.parametrize(
    ("layout", "cell", "origin", "code"),
    [
        (HMS, "9" * 309 + ":00:00", None, "layout_elapsed_hms_invalid"),
        (HMS, "9" * 5000 + ":00:00", None, "layout_elapsed_hms_invalid"),
        (ISO, "0001-01-01T00:00:00+01:00", None, "timestamp_format_invalid"),
        (PLAIN, "1e20", datetime(2026, 1, 1, tzinfo=UTC), "time_not_numeric"),
    ],
    ids=["hms_309_digits", "hms_5000_digits", "iso_year_one_offset", "plain_1e20"],
)
def test_a_time_past_the_range_of_numbers_or_dates_refuses_at_its_cell(layout, cell, origin, code):
    result = execute(
        f"t,v\n{cell},1\n".encode(),
        layout,
        timezone=None,
        origin_ts_utc=origin,
        origin_kind=None if origin is None else "declared",
    )

    assert result["raw_records"] == []
    assert (result["error_code"], result["error_context"]["row"]) == (code, 2)
    assert result["error_context"]["column"] == "t"


def test_a_header_that_does_not_tokenize_strictly_refuses():
    code, context = _refusal(b't,"v\n0,1\n', PLAIN)

    assert (code, context["failure"], context["row"]) == ("csv_parse_invalid", "tokenize", 1)


@pytest.mark.parametrize("marker", ["ERR", "NA"])
def test_a_missing_marker_in_the_units_row_is_no_unit(marker):
    layout = profile(["t", "v"], [HOURS, value()], units="row_below_header", missing=("ERR",))

    result = execute(f"t,v\nh,{marker}\n0,1\n".encode(), layout, timezone=None)

    assert [reading[2] for reading in readings(result)] == [None]


def test_a_one_microsecond_restart_far_from_the_epoch_refuses():
    data = b"t,v\n2250-01-01T00:00:00.000002Z,1\n2250-01-01T00:00:00.000001Z,2\n"

    code, context = _refusal(data, ISO)

    assert (code, context["row"]) == ("clock_restart", 3)


@pytest.mark.parametrize("expected", ["Time (h)", "Time [min]"])
def test_a_time_unit_in_the_header_cannot_override_or_contradict_the_clock(expected):
    layout = profile([expected, "pH"], [HOURS, value()])
    code, detail = _refusal(b"Time [min],pH\n30,7.1\n", layout)
    assert (code, detail["value"], detail["declared_unit"]) == ("layout_unit_conflict", "min", "h")
    assert "uses minutes" in safe_failure_message(code, detail)


def test_elapsed_units_allow_aliases_but_refuse_unknown_units():
    layout = profile(["Time", "pH"], [HOURS, value()], units="row_below_header")
    parsed = execute(b"Time,pH\n[Hrs],pH\n1.5,7\n", layout, timezone=None)
    assert parsed["raw_records"][0]["time_hours"] == 1.5
    code, detail = _refusal(b"Time,pH\nms,pH\n100,7\n", layout)
    assert code == "layout_unit_conflict"
    assert safe_failure_message(code, detail) == (
        "Row 2, column 'Time' uses 'ms', which fermPlot cannot read as a time unit. "
        "The source profile uses hours. "
        "Export elapsed time in seconds, minutes, hours or days and label it accordingly."
    )


@pytest.mark.parametrize(
    "header",
    ["Time D", "Time H", "Time S", "Time of day", "Time-of-day", "Time_of_day", "Time (hour(s))"],
)
def test_a_time_label_does_not_override_the_reviewed_hours(header):
    layout = profile([header, "pH"], [HOURS, value()])
    parsed = execute(f"{header},pH\n1.5,7\n".encode(), layout, timezone=None)
    assert parsed["raw_records"][0]["time_hours"] == 1.5


@pytest.mark.parametrize("unit", ["hrs.", "Std", "hour(s)", "n/a", "--"])
def test_a_recognized_alias_or_missing_marker_keeps_the_approved_scale(unit):
    layout = profile(["Time", "pH"], [HOURS, value()], units="row_below_header", missing=("--",))
    parsed = execute(f"Time,pH\n{unit},pH\n1.5,7\n".encode(), layout, timezone=None)
    assert parsed["raw_records"][0]["time_hours"] == 1.5


def test_a_punctuated_minute_unit_is_a_scale_for_both_preview_and_conflict():
    header = ["Time (min.)", "pH (-)"]
    data = b"Time (min.),pH (-)\n30,7.1\n"
    minutes = {"role": "time", "time": {"kind": "elapsed", "unit": "min"}}
    parsed = execute(data, profile(header, [minutes, value()]), timezone=None)
    assert parsed["raw_records"][0]["time_hours"] == 0.5
    code, detail = _refusal(data, profile(header, [HOURS, value()]))
    assert "uses minutes. The source profile uses hours." in safe_failure_message(code, detail)
