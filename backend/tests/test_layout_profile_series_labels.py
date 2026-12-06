"""Value columns labelled with their series: several vessels side by side, one read at a time."""

import json

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import parse_profile
from app.core.layout_profile.refusal import LayoutRefusal
from tests.layout_profile_fixtures import (
    HOURS,
    SAMPLE_CODE,
    SERIES_KEY,
    TAG,
    document,
    labelled,
    timestamp,
)
from tests.workbook_fixtures import Cell, one_sheet, read_ok, refusal, sheet_profile

SHARED = ["Time (h)", "pH R1", "DO R1 (%)", "pH R2", "DO R2 (%)"]
OWN_CLOCKS = ["Time R1", "pH R1", "Time R2", "pH R2"]
SHARED_COLUMNS = [HOURS, labelled("R1"), labelled("R1"), labelled("R2"), labelled("R2")]
OWN_COLUMNS = [HOURS, labelled("R1", 0), HOURS, labelled("R2", 2)]


def _profile(find, columns, select, **fields):
    return parse_profile(json.dumps(document(find, columns, series=select, **fields)))


def _readings(result) -> list[tuple[int, str, float | None]]:
    assert result["success"], result.get("error")
    return [
        (record["row_index"], record["column_name"], record["value_numeric"])
        for record in result["raw_records"]
    ]


def _refusal(data: bytes, layout) -> tuple[str, dict[str, object]]:
    result = execute(data, layout, timezone=None)
    assert not result["success"]
    assert result["raw_records"] == []
    return result["error_code"], result["error_context"]


@pytest.mark.parametrize(
    ("find", "columns", "select", "fields", "message"),
    [
        (
            ["Time (h)", "pH R1", "pH"],
            [HOURS, labelled("R1"), {"role": "value", "time_column": 0}],
            "R1",
            {},
            "value column 2 declares no series, but value column 1 does",
        ),
        (
            ["t", "tag", "v"],
            [timestamp(), TAG, labelled("R1", 0)],
            "R1",
            {"shape": "long", "units": "none"},
            "value column 2 declares a series, which only a wide timeseries table reads",
        ),
        (
            ["Time (h)", "Sample", "Glucose"],
            [HOURS, SAMPLE_CODE, labelled("R1")],
            "R1",
            {"target": "samples"},
            "value column 2 declares a series, which only a wide timeseries table reads",
        ),
        (
            ["Time (h)", "Vessel", "pH R1"],
            [HOURS, SERIES_KEY, labelled("R1")],
            "R1",
            {},
            "column 1 has the series_key role, but value columns declare their series",
        ),
        (
            SHARED,
            SHARED_COLUMNS,
            "R3",
            {},
            "series selects 'R3', which no value column declares",
        ),
    ],
)
def test_a_profile_whose_labels_do_not_fit_is_refused_naming_the_column(
    find, columns, select, fields, message
):
    with pytest.raises(LayoutRefusal) as caught:
        _profile(find, columns, select, **fields)

    assert caught.value.code == "layout_profile_invalid"
    assert message in caught.value.context["problems"][0]["message"]


@pytest.mark.parametrize("label", [" R1", "R1 ", "", "R" * 101, 1])
def test_a_label_that_is_padded_blank_too_long_or_not_text_is_refused_at_its_column(label):
    columns = [HOURS, labelled("R1"), labelled("R1"), labelled(label), labelled("R2")]

    with pytest.raises(LayoutRefusal) as caught:
        _profile(SHARED, columns, "R1")

    assert caught.value.context["problems"][0]["loc"] == "columns.3.value.series"


def test_a_label_need_not_appear_in_its_header_text():
    layout = _profile(["Time (h)", "pH", "DO (%)"], [HOURS, labelled("A"), labelled("B")], "B")

    assert _readings(execute(b"Time (h),pH,DO (%)\n0,7,50\n", layout, timezone=None)) == [
        (1, "DO (%)", 50.0)
    ]


def test_vessels_may_repeat_a_header_text_that_one_vessel_may_not():
    find = ["Time (h)", "pH", "DO (%)", "pH", "DO (%)"]
    data = b"Time (h),pH,DO (%),pH,DO (%)\n0,7.0,50,6.8,40\n"

    second = execute(data, _profile(find, SHARED_COLUMNS, "R2"), timezone=None)
    with pytest.raises(LayoutRefusal) as caught:
        _profile(
            find, [HOURS, labelled("R1"), labelled("R1"), labelled("R1"), labelled("R2")], "R1"
        )

    assert _readings(second) == [(1, "pH", 6.8), (1, "DO (%)", 40.0)]
    assert (
        "value columns of one series repeat the header text ['pH']"
        in (caught.value.context["problems"][0]["message"])
    )


def test_a_shared_time_column_reads_only_the_selected_series():
    data = b"Time (h),pH R1,DO R1 (%),pH R2,DO R2 (%)\n0,7.0,50,6.8,-\n1,-,49,6.9,40\n"

    first = execute(data, _profile(SHARED, SHARED_COLUMNS, "R1", missing=("-",)), timezone=None)
    second = execute(data, _profile(SHARED, SHARED_COLUMNS, "R2", missing=("-",)), timezone=None)

    assert _readings(first) == [
        (1, "pH R1", 7.0),
        (1, "DO R1 (%)", 50.0),
        (2, "pH R1", None),
        (2, "DO R1 (%)", 49.0),
    ]
    assert _readings(second) == [
        (1, "pH R2", 6.8),
        (1, "DO R2 (%)", None),
        (2, "pH R2", 6.9),
        (2, "DO R2 (%)", 40.0),
    ]
    assert first["raw_records"][1]["unit_raw"] == "%"
    assert first["metadata"]["accounting"]["records_per_channel"] == {"pH R1": 2, "DO R1 (%)": 2}


def test_each_vessel_reads_on_its_own_clock_and_another_vessels_clock_is_never_read():
    data = b"Time R1,pH R1,Time R2,pH R2\n0,7.0,5,6.8\n1,7.1,x,6.9\n2,7.2,,abc\n"

    result = execute(data, _profile(OWN_CLOCKS, OWN_COLUMNS, "R1"), timezone=None)

    assert _readings(result) == [(1, "pH R1", 7.0), (2, "pH R1", 7.1), (3, "pH R1", 7.2)]
    assert [record["time_hours"] for record in result["raw_records"]] == [0.0, 1.0, 2.0]
    assert result["metadata"]["accounting"]["rows_read"] == 3


@pytest.mark.parametrize(
    ("rows", "code", "column", "text"),
    [
        (b"0,7.0,0,6.8\n1,7.1,1,abc\n", "value_not_numeric", "pH R2", "abc"),
        (b"0,7.0,0,6.8\n1,7.1,x,6.9\n", "time_not_numeric", "Time R2", "x"),
        (b"0,7.0,2,6.8\n1,7.1,1,6.9\n", "clock_restart", "Time R2", "1"),
        (b"0,7.0,0,6.8\n1,7.1,,6.9\n", "time_missing", "Time R2", ""),
    ],
)
def test_a_bad_cell_refuses_only_the_series_that_reads_it_naming_the_cell(rows, code, column, text):
    data = b"Time R1,pH R1,Time R2,pH R2\n" + rows

    first = execute(data, _profile(OWN_CLOCKS, OWN_COLUMNS, "R1"), timezone=None)
    error_code, context = _refusal(data, _profile(OWN_CLOCKS, OWN_COLUMNS, "R2"))

    assert _readings(first) == [(1, "pH R1", 7.0), (2, "pH R1", 7.1)]
    assert (error_code, context["row"], context["column"], context["value"]) == (
        code,
        3,
        column,
        text,
    )


def test_a_workbook_cell_of_another_series_is_never_read():
    rows = [
        ["Time (h)", "pH R1", "pH R2"],
        [0, 7.0, Cell("#DIV/0!", formula="1/0", error=True)],
        [1, 7.1, Cell(None, formula="C2*2")],
        [2, 7.2, True],
    ]
    data = one_sheet(rows)
    columns = [HOURS, labelled("R1"), labelled("R2")]

    first = read_ok(data, sheet_profile(rows[0], columns, units="none", series="R1"))
    code, context = refusal(data, sheet_profile(rows[0], columns, units="none", series="R2"))

    assert _readings(first) == [(1, "pH R1", 7.0), (2, "pH R1", 7.1), (3, "pH R1", 7.2)]
    assert (code, context["cell"]) == ("layout_cell_error", "'Vessel 1'!C2")


def test_a_row_holding_only_another_series_error_value_is_read_not_blank():
    rows = [["Time (h)", "pH R1", "pH R2"], [0, 7.0, 6.8], [None, None, Cell("#N/A", error=True)]]
    columns = [HOURS, labelled("R1"), labelled("R2")]

    result = read_ok(one_sheet(rows), sheet_profile(rows[0], columns, units="none", series="R1"))

    accounting = result["metadata"]["accounting"]
    assert (accounting["rows_read"], accounting["blank_rows"]) == (2, 0)
