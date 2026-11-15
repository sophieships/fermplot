"""A worksheet read under a layout profile: one sheet, one table, every cell typed or refused."""

from datetime import date, datetime, time, timedelta

import pytest

from app.core.layout_profile import workbook as workbook_reader
from app.core.layout_profile import xlsx_parts
from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import MAX_COLUMNS
from app.services.ingestion_failure_messages import safe_failure_message
from tests.layout_profile_fixtures import HOURS, readings, timestamp, value
from tests.workbook_fixtures import (
    GROUPED,
    PERCENT,
    THOUSANDS,
    Cell,
    Sheet,
    one_sheet,
    part,
    sheet_profile,
    with_part,
    workbook,
)

BERLIN = "Europe/Berlin"
STAMP = sheet_profile(["Timestamp", "pH"], [timestamp(), value()], units="none")
ELAPSED = sheet_profile(["Time (h)", "pH"], [HOURS, value()], units="none")
HMS = {"role": "time", "time": {"kind": "elapsed_hms"}}
MINUTES = {"role": "time", "time": {"kind": "elapsed", "unit": "min"}}
UNREAD = {"role": "unread", "reason": "comment"}
SHEET = "xl/worksheets/sheet1.xml"
WALL = datetime.fromisoformat


def _read(data, layout, timezone=None):
    result = execute(data, layout, timezone=timezone)
    assert result["success"], result.get("error")
    return result


def _refusal(data, layout, timezone=None):
    result = execute(data, layout, timezone=timezone)
    assert not result["success"]
    assert result["raw_records"] == []
    return result["error_code"], result["error_context"]


def test_a_sheet_reads_its_table_below_a_title_block_wherever_the_header_starts():
    started = WALL("2026-03-01T08:00")
    report = Sheet(
        [
            ["Fermentation report"],
            ["Operator", "A. N. Other"],
            [],
            [None, "Timestamp", "pH", "Feed"],
            [None, None, None, "(mL/h)"],
            [None, started, 7.01, Cell(1.5, formula="2-0.5")],
            [None, started + timedelta(minutes=30), 6.98, Cell(2.0, formula="1+1")],
        ],
        merges=["A1:D1"],
        hidden_rows=[7],
        hidden_columns=[(3, 3)],
    )
    data = workbook({"Notes": Sheet([["Timestamp", "pH", "Feed"]]), "Vessel 1": report})
    layout = sheet_profile(
        ["Timestamp", "pH", "Feed"], [timestamp(), value(), value()], units="row_below_header"
    )

    result = _read(data, layout, BERLIN)

    assert readings(result) == [
        (5, "pH", None, 0.0, "2026-03-01T07:00:00+00:00", 7.01),
        (5, "Feed", "mL/h", 0.0, "2026-03-01T07:00:00+00:00", 1.5),
        (6, "pH", None, 0.5, "2026-03-01T07:30:00+00:00", 6.98),
        (6, "Feed", "mL/h", 0.5, "2026-03-01T07:30:00+00:00", 2.0),
    ]
    first = result["raw_records"][1]
    assert (first["time_raw"], first["value_raw"]) == ("2026-03-01T08:00:00", "1.5")
    assert first["channel_descriptor"] == {
        "header": "Feed",
        "tag": None,
        "unit": "mL/h",
        "sheet": "Vessel 1",
        "column": "D",
    }
    assert result["metadata"]["total_rows"] == 7
    assert result["metadata"]["accounting"] == {
        "preamble_rows": 3,
        "header_row": 4,
        "units_row": 5,
        "rows_read": 2,
        "rows_excluded": 0,
        "blank_rows": 0,
        "records_per_channel": {"pH": 2, "Feed": 2},
        "sheet": "Vessel 1",
        "sheet_hidden": False,
        "date_epoch": 1900,
        "header_rows": 1,
        "hidden_rows": 1,
        "hidden_columns": 1,
    }


def test_a_merged_group_label_names_every_column_of_its_span():
    rows = [
        ["Time (h)", "HPLC (g/L)", None, "pH"],
        [None, "Glucose", "Ethanol", None],
        [0, 20.5, 0, 7.0],
        [1.5, 18.25, 1.125, 6.9],
    ]
    data = one_sheet(rows, merges=["A1:A2", "B1:C1", "D1:D2"])
    find = ["Time (h)", "HPLC (g/L) / Glucose", "HPLC (g/L) / Ethanol", "pH"]
    layout = sheet_profile(find, [HOURS, value(), value(), value()], header_rows=2)

    result = _read(data, layout)

    assert readings(result)[:3] == [
        (2, "HPLC (g/L) / Glucose", "g/L", 0.0, None, 20.5),
        (2, "HPLC (g/L) / Ethanol", "g/L", 0.0, None, 0.0),
        (2, "pH", None, 0.0, None, 7.0),
    ]
    accounting = result["metadata"]["accounting"]
    assert (accounting["header_rows"], accounting["rows_read"]) == (2, 2)


def test_the_profile_names_each_combined_header_cell_or_the_header_is_not_found():
    data = one_sheet([["Time (h)", "HPLC (g/L)"], [None, "Glucose"], [0, 20.5]], merges=["A1:A2"])
    layout = sheet_profile(["Time (h)", "Glucose"], [HOURS, value()], header_rows=2)

    assert _refusal(data, layout)[0] == "layout_header_not_found"


@pytest.mark.parametrize("date1904", [False, True])
def test_a_typed_date_is_read_under_the_workbook_epoch(date1904):
    rows = [["Timestamp", "pH"], [WALL("2026-03-29T01:30"), 7.0], [date(2026, 3, 30), 7.1]]

    result = _read(one_sheet(rows, date1904=date1904), STAMP, BERLIN)

    assert [(r["time_raw"], r["ts_utc"].isoformat()) for r in result["raw_records"]] == [
        ("2026-03-29T01:30:00", "2026-03-29T00:30:00+00:00"),
        ("2026-03-30", "2026-03-29T22:00:00+00:00"),
    ]
    assert result["metadata"]["accounting"]["date_epoch"] == (1904 if date1904 else 1900)


def test_a_text_time_reads_only_under_the_declared_format():
    layout = sheet_profile(
        ["Timestamp", "pH"],
        [timestamp("dd.mm.yyyy hh:mm:ss"), value()],
        units="none",
        decimal=",",
    )

    result = _read(
        one_sheet([["Timestamp", "pH"], ["01.03.2026 08:00:00", "7,25"]]), layout, BERLIN
    )
    code, context = _refusal(
        one_sheet([["Timestamp", "pH"], ["2026-03-01T08:00:00", 7.25]]), layout, BERLIN
    )

    assert readings(result) == [(1, "pH", None, 0.0, "2026-03-01T07:00:00+00:00", 7.25)]
    assert (code, context["cell"]) == ("timestamp_format_invalid", "'Vessel 1'!A2")


def test_an_elapsed_column_reads_a_duration_as_its_length_and_a_number_in_its_unit():
    rows = [
        ["Time", "pH"],
        [time(0, 30), 7.0],
        [45, 7.1],
        [timedelta(hours=36, minutes=30), 7.2],
        [2250, 7.3],
    ]
    layout = sheet_profile(["Time", "pH"], [MINUTES, value()], units="none")

    records = _read(one_sheet(rows), layout)["raw_records"]

    assert [(r["time_raw"], r["time_hours"]) for r in records] == [
        ("00:30:00", 0.5),
        ("45", 0.75),
        ("PT36H30M0S", 36.5),
        ("2250", 37.5),
    ]


def test_an_elapsed_hms_column_reads_durations_and_times_of_day():
    rows = [["Time", "pH"], [time(0, 0, 1, 500_000), 7.0], [timedelta(hours=25), 7.1]]
    layout = sheet_profile(["Time", "pH"], [HMS, value()], units="none")

    records = _read(one_sheet(rows), layout)["raw_records"]

    assert [r["time_raw"] for r in records] == ["00:00:01.500000", "PT25H0M0S"]
    assert records[1]["time_hours"] == 25


def test_a_number_is_its_stored_value_in_the_shortest_text_that_reads_back_as_it():
    rows = [
        ["Time (h)", "v"],
        [0, 0.1],
        [1, 3.0],
        [2, 1e-3],
        [3, -0.0],
        [4, Cell(1234.5678, GROUPED)],
    ]

    records = _read(one_sheet(rows), sheet_profile(["Time (h)", "v"], [HOURS, value()]))[
        "raw_records"
    ]

    assert [(r["value_raw"], r["value_numeric"]) for r in records] == [
        ("0.1", 0.1),
        ("3", 3.0),
        ("0.001", 0.001),
        ("-0", -0.0),
        ("1234.5678", 1234.5678),
    ]


def test_a_hidden_sheet_is_read_and_counted():
    data = workbook({"Vessel 1": Sheet([["Time (h)", "pH"], [0, 7.0]], state="hidden")})

    result = _read(data, ELAPSED)

    assert result["metadata"]["accounting"]["sheet_hidden"] is True
    assert readings(result) == [(1, "pH", None, 0.0, None, 7.0)]


def test_an_error_value_in_an_unread_column_is_kept_as_its_text():
    rows = [["Time (h)", "pH", "Note"], [0, 7.0, Cell("#N/A", error=True)]]
    layout = sheet_profile(["Time (h)", "pH", "Note"], [HOURS, value(), UNREAD], units="none")

    assert readings(_read(one_sheet(rows), layout)) == [(1, "pH", None, 0.0, None, 7.0)]


def _profile_case(rows, layout=ELAPSED, timezone=None, **fields):
    return one_sheet(rows, **fields), layout, timezone


CELL_CASES = [
    (
        _profile_case([["Time (h)", "pH"], [0, Cell(None, formula="A2*2")]]),
        "layout_formula_uncached",
        "'Vessel 1'!B2",
        "",
    ),
    (
        _profile_case([["Time (h)", "pH"], [0, Cell("#DIV/0!", formula="1/0", error=True)]]),
        "layout_cell_error",
        "'Vessel 1'!B2",
        "#DIV/0!",
    ),
    (
        _profile_case([["Time (h)", "pH"], [0, 7.0], [Cell("#N/A", error=True), 7.1]]),
        "layout_cell_error",
        "'Vessel 1'!A3",
        "#N/A",
    ),
    (
        _profile_case([["Time (h)", "pH"], [0, True]]),
        "layout_cell_type_mismatch",
        "'Vessel 1'!B2",
        "TRUE",
    ),
    (
        _profile_case([["Time (h)", "pH"], [0, date(2026, 3, 1)]]),
        "layout_cell_type_mismatch",
        "'Vessel 1'!B2",
        "2026-03-01",
    ),
    (
        _profile_case([["Timestamp", "pH"], [46082.5, 7.0]], STAMP, BERLIN),
        "layout_cell_type_mismatch",
        "'Vessel 1'!A2",
        "46082.5",
    ),
    (
        _profile_case([["Time (h)", "pH"], [WALL("2026-03-01T08:00"), 7.0]]),
        "layout_cell_type_mismatch",
        "'Vessel 1'!A2",
        "2026-03-01T08:00:00",
    ),
    (
        _profile_case([["Time", "pH"], [1.5, 7.0]], sheet_profile(["Time", "pH"], [HMS, value()])),
        "layout_cell_type_mismatch",
        "'Vessel 1'!A2",
        "1.5",
    ),
    (
        _profile_case([["Time (h)", "pH"], [0, Cell(0.45, PERCENT)]]),
        "layout_display_scaled",
        "'Vessel 1'!B2",
        "0.45",
    ),
    (
        _profile_case([["Time (h)", "pH"], [0, Cell(45000, THOUSANDS)]]),
        "layout_display_scaled",
        "'Vessel 1'!B2",
        "45000",
    ),
    (
        _profile_case([["Time (h)", "pH"], [0, "seven"]]),
        "value_not_numeric",
        "'Vessel 1'!B2",
        "seven",
    ),
    (
        _profile_case([["Timestamp", "pH"], [WALL("2026-03-01T08:00"), 7.0]], STAMP),
        "timestamp_timezone_required",
        "'Vessel 1'!A2",
        "2026-03-01T08:00:00",
    ),
]


@pytest.mark.parametrize(("case", "code", "cell", "text"), CELL_CASES)
def test_a_cell_that_breaks_a_rule_refuses_the_file_and_names_the_sheet_cell(
    case, code, cell, text
):
    refused, context = _refusal(*case)

    assert (refused, context["cell"], context["sheet"], context["value"]) == (
        code,
        cell,
        "Vessel 1",
        text,
    )
    assert safe_failure_message(refused, context).startswith(f"Cell {cell}, column ")


def test_a_sheet_name_with_a_quote_is_doubled_in_a_cell_reference():
    data = one_sheet([["Time (h)", "pH"], [0, "seven"]], name="O'Brien")
    layout = sheet_profile(["Time (h)", "pH"], [HOURS, value()], sheet="O'Brien")

    assert _refusal(data, layout)[1]["cell"] == "'O''Brien'!B2"


@pytest.mark.parametrize(
    ("rows", "fields", "code", "cell"),
    [
        (
            [["Time (h)", "pH"], [0, 7.0], [None, 7.1]],
            {"merges": ["A2:A3"]},
            "layout_merged_data_cell",
            "'Vessel 1'!A2",
        ),
        (
            [["Time (h)", "pH"], [0, 7.0, "checked"]],
            {},
            "layout_cell_outside_table",
            "'Vessel 1'!C2",
        ),
        (
            [["Time (h)", "pH"], [0, 7.0, Cell(None, formula="A2")]],
            {},
            "layout_cell_outside_table",
            "'Vessel 1'!C2",
        ),
        (
            [["Time (h)", "pH", "DO"], [0, 7.0, 50]],
            {},
            "layout_header_cell_unnamed",
            "'Vessel 1'!C1",
        ),
        (
            [["Time (h)", 0, 1], ["pH", 7.0, 7.1]],
            {"left": 1, "top": 3},
            "layout_sheet_transposed",
            "'Vessel 1'!B4",
        ),
    ],
)
def test_a_sheet_outside_one_table_refuses_and_names_the_cell(rows, fields, code, cell):
    refused, context = _refusal(one_sheet(rows, **fields), ELAPSED)

    assert (refused, context["cell"]) == (code, cell)
    assert cell in safe_failure_message(refused, context)


def test_a_merged_cell_above_the_header_belongs_to_its_top_left_cell():
    rows = [["Run 7", None], ["Time (h)", "pH"], [0, 7.0]]

    assert readings(_read(one_sheet(rows, merges=["A1:B1"]), ELAPSED)) == [
        (2, "pH", None, 0.0, None, 7.0)
    ]


def test_a_text_report_has_no_header():
    rows = [["Summary of run 7"], ["The culture grew well."], ["pH held near 7."]]

    code, context = _refusal(one_sheet(rows), ELAPSED)

    assert (code, context["rows_searched"]) == ("layout_header_not_found", 3)


def test_a_sheet_the_workbook_does_not_hold_refuses():
    data = workbook({"Vessel 2": Sheet([["Time (h)", "pH"]]), "Notes": Sheet([[]])})

    code, context = _refusal(data, ELAPSED)

    assert (code, context["sheets"]) == ("layout_sheet_not_found", ["Vessel 2", "Notes"])
    assert safe_failure_message(code, context) == (
        "The workbook has no worksheet named 'Vessel 1'."
    )


def test_a_chart_sheet_is_not_a_worksheet():
    data = one_sheet([["Time (h)", "pH"]])
    rels = part(data, "xl/_rels/workbook.xml.rels").replace(b"/worksheet", b"/chartsheet")

    code, context = _refusal(with_part(data, "xl/_rels/workbook.xml.rels", rels), ELAPSED)

    assert (code, context["kind"]) == ("layout_sheet_not_found", "chartsheet")


DOCTYPE = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">]>'


@pytest.mark.parametrize(
    ("member", "content", "failure"),
    [
        (SHEET, DOCTYPE + b"<worksheet/>", "dtd"),
        ("xl/sharedStrings.xml", DOCTYPE + b"<sst>&a;</sst>", "dtd"),
        ("[Content_Types].xml", DOCTYPE + b"<Types/>", "dtd"),
        ("xl/workbook.xml", b"<workbook><sheets>", "xml"),
        ("xl/sharedStrings.xml", b'<sst xmlns="x"></sst>', "calamine"),
        (
            SHEET,
            (
                b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                b'<sheetData><row><c r="1A"><v>1</v></c></row></sheetData></worksheet>'
            ),
            "reference",
        ),
    ],
)
def test_a_part_that_is_not_a_plain_workbook_part_refuses(member, content, failure):
    data = with_part(one_sheet([["Time (h)", "pH"], [0, 7.0]]), member, content)

    code, context = _refusal(data, ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", failure)


def test_a_file_that_is_not_a_zip_archive_refuses():
    code, context = _refusal(b"Time (h),pH\n0,7\n", ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", "zip")


def test_a_workbook_without_its_workbook_part_refuses():
    data = with_part(one_sheet([["Time (h)", "pH"]]), "xl/workbook.xml", b"")
    renamed = data.replace(b"xl/workbook.xml", b"xl/notebook.xml")

    code, context = _refusal(renamed, ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", "member_missing")


@pytest.mark.parametrize(
    ("module", "name", "limit", "bound"),
    [
        (xlsx_parts, "MAX_MEMBERS", 3, "members"),
        (xlsx_parts, "MAX_MEMBER_BYTES", 200, "member_bytes"),
        (xlsx_parts, "MAX_READ_BYTES", 2_000, "read_bytes"),
        (xlsx_parts, "MAX_CELLS", 3, "cells"),
        (workbook_reader, "MAX_BYTES", 100, "bytes"),
    ],
)
def test_a_workbook_past_a_bound_refuses(monkeypatch, module, name, limit, bound):
    monkeypatch.setattr(module, name, limit)
    data = one_sheet([["Time (h)", "pH"], [0, 7.0], [1, 7.1]])

    code, context = _refusal(data, ELAPSED)

    assert (code, context["bound"], context["limit"]) == ("layout_bound_exceeded", bound, limit)
    assert context["found"] > limit
    assert str(limit) in safe_failure_message(code, context)


def test_a_sheet_with_more_merged_ranges_than_the_bound_refuses(monkeypatch):
    monkeypatch.setattr(xlsx_parts, "MAX_MERGES", 2)
    data = one_sheet([["Run 7"], ["Time (h)", "pH"], [0, 7.0]], merges=["A1:B1", "C1:D1", "E1:F1"])

    code, context = _refusal(data, ELAPSED)

    assert (code, context["bound"], context["found"]) == ("layout_bound_exceeded", "merges", 3)
    assert "2 merged ranges" in safe_failure_message(code, context)


OTHER_NAMESPACE = (
    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
    'xmlns:o="urn:other"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Time (h)</t>'
    '</is></c><c r="B1" t="inlineStr"><is><t>pH</t></is></c></row><o:row r="2">'
    '<o:c r="A2"><o:v>0</o:v></o:c>{cell}</o:row></sheetData></worksheet>'
)


@pytest.mark.parametrize(
    ("cell", "code"),
    [
        ('<o:c r="B2"><o:f>A2*2</o:f></o:c>', "layout_formula_uncached"),
        ('<o:c r="B2" t="e"><o:v>#N/A</o:v></o:c>', "layout_cell_error"),
    ],
)
def test_a_cell_in_another_namespace_is_checked_as_calamine_reads_it(cell, code):
    data = with_part(one_sheet([[]]), SHEET, OTHER_NAMESPACE.format(cell=cell).encode())

    refused, context = _refusal(data, ELAPSED)

    assert (refused, context["cell"]) == (code, "'Vessel 1'!B2")


def test_the_range_calamine_reads_is_bounded_whatever_the_scan_counted(monkeypatch):
    monkeypatch.setattr(xlsx_parts, "MAX_CELLS", 3)
    monkeypatch.setattr(xlsx_parts._SheetScan, "_close_cell", lambda scan, cell: None)

    code, context = _refusal(one_sheet([["Time (h)", "pH"], [0, 7.0]]), ELAPSED)

    assert (code, context["bound"], context["found"]) == ("layout_bound_exceeded", "cells", 4)


def test_a_header_is_found_past_a_partial_match_of_its_leading_cells():
    blank = {"role": "unread", "reason": "other"}
    layout = sheet_profile(["", "", "Time (h)", "pH"], [blank, blank, HOURS, value(2)])

    result = _read(
        one_sheet([[None, None, None, "Time (h)", "pH"], [None, None, None, 0, 7.0]]), layout
    )

    assert readings(result) == [(1, "pH", None, 0.0, None, 7.0)]
    assert result["raw_records"][0]["channel_descriptor"]["column"] == "E"


def test_a_cell_past_the_column_bound_refuses():
    data = workbook({"Vessel 1": Sheet([["x"]], left=MAX_COLUMNS)})

    code, context = _refusal(data, ELAPSED)

    assert (code, context["bound"], context["found"]) == (
        "layout_bound_exceeded",
        "columns",
        MAX_COLUMNS + 1,
    )
