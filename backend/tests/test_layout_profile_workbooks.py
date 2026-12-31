"""A worksheet read under a layout profile: one sheet, one table, every cell typed or refused."""

from datetime import date, datetime, time, timedelta

import pytest

from app.services.ingestion_failure_messages import safe_failure_message
from tests.layout_profile_fixtures import HOURS, readings, timestamp, value
from tests.workbook_fixtures import (
    ELAPSED,
    GROUPED,
    PERCENT,
    THOUSANDS,
    Cell,
    Sheet,
    one_sheet,
    part,
    read_ok,
    refusal,
    sheet_profile,
    with_part,
    workbook,
)

BERLIN = "Europe/Berlin"
STAMP = sheet_profile(["Timestamp", "pH"], [timestamp(), value()], units="none")
HMS = {"role": "time", "time": {"kind": "elapsed_hms"}}
MINUTES = {"role": "time", "time": {"kind": "elapsed", "unit": "min"}}
UNREAD = {"role": "unread", "reason": "comment"}
SHEET = "xl/worksheets/sheet1.xml"
WALL = datetime.fromisoformat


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

    result = read_ok(data, layout, BERLIN)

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
        "rows_unread": 0,
        "blank_rows": 0,
        "unread_row_numbers": [],
        "unread_sample": [],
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

    result = read_ok(data, layout)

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

    assert refusal(data, layout)[0] == "layout_header_not_found"


@pytest.mark.parametrize("date1904", [False, True])
def test_a_typed_date_is_read_under_the_workbook_epoch(date1904):
    rows = [["Timestamp", "pH"], [WALL("2026-03-29T01:30"), 7.0], [date(2026, 3, 30), 7.1]]

    result = read_ok(one_sheet(rows, date1904=date1904), STAMP, BERLIN)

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

    result = read_ok(
        one_sheet([["Timestamp", "pH"], ["01.03.2026 08:00:00", "7,25"]]), layout, BERLIN
    )
    code, context = refusal(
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

    records = read_ok(one_sheet(rows), layout)["raw_records"]

    assert [(r["time_raw"], r["time_hours"]) for r in records] == [
        ("00:30:00", 0.5),
        ("45", 0.75),
        ("PT36H30M0S", 36.5),
        ("2250", 37.5),
    ]


def test_an_elapsed_hms_column_reads_durations_and_times_of_day():
    rows = [["Time", "pH"], [time(0, 0, 1, 500_000), 7.0], [timedelta(hours=25), 7.1]]
    layout = sheet_profile(["Time", "pH"], [HMS, value()], units="none")

    records = read_ok(one_sheet(rows), layout)["raw_records"]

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

    records = read_ok(one_sheet(rows), sheet_profile(["Time (h)", "v"], [HOURS, value()]))[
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

    result = read_ok(data, ELAPSED)

    assert result["metadata"]["accounting"]["sheet_hidden"] is True
    assert readings(result) == [(1, "pH", None, 0.0, None, 7.0)]


def test_an_error_value_in_an_unread_column_is_kept_as_its_text():
    rows = [["Time (h)", "pH", "Note"], [0, 7.0, Cell("#N/A", error=True)]]
    layout = sheet_profile(["Time (h)", "pH", "Note"], [HOURS, value(), UNREAD], units="none")

    assert readings(read_ok(one_sheet(rows), layout)) == [(1, "pH", None, 0.0, None, 7.0)]


def _profile_case(rows, layout=ELAPSED, timezone=None, **fields):
    return one_sheet(rows, **fields), layout, timezone


CELL_CASES = [
    (
        _profile_case([["Time (h)", "pH"], [0, Cell(None, formula="A2*2")]]),
        "layout_formula_uncached",
        "'Vessel 1'!B2",
        "=A2*2",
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
    refused, context = refusal(*case)

    assert (refused, context["cell"], context["sheet"], context["value"]) == (
        code,
        cell,
        "Vessel 1",
        text,
    )
    assert safe_failure_message(refused, context).startswith(f"Cell {cell}, column ")


@pytest.mark.parametrize(
    ("typed", "kind"),
    [
        (True, "a boolean"),
        (date(2026, 3, 1), "a date"),
        (WALL("2026-03-01T08:00"), "a date and time"),
        (time(8, 30), "a time of day"),
        (timedelta(hours=2), "a duration"),
    ],
)
def test_a_typed_cell_in_a_value_column_is_refused_naming_its_type(typed, kind):
    refused, context = refusal(*_profile_case([["Time (h)", "pH"], [0, typed]]))

    assert safe_failure_message(refused, context).endswith(f" is {kind}, not a number.")


def test_a_sheet_name_with_a_quote_is_doubled_in_a_cell_reference():
    data = one_sheet([["Time (h)", "pH"], [0, "seven"]], name="O'Brien")
    layout = sheet_profile(["Time (h)", "pH"], [HOURS, value()], sheet="O'Brien")

    assert refusal(data, layout)[1]["cell"] == "'O''Brien'!B2"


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
    refused, context = refusal(one_sheet(rows, **fields), ELAPSED)

    assert (refused, context["cell"]) == (code, cell)
    assert cell in safe_failure_message(refused, context)


@pytest.mark.parametrize(
    ("rows", "cell"),
    [
        ([["Time (h)", "pH"], [0, "_x0000_"]], "'Vessel 1'!B2"),
        ([["Run _x0000_7"], ["Time (h)", "pH"], [0, 7.0]], "'Vessel 1'!A1"),
        ([["Time (h)", "pH"], [0, 7.0], [1, 7.1, "note_x0000_"]], "'Vessel 1'!C3"),
    ],
)
def test_an_escaped_nul_in_any_text_cell_refuses_without_repeating_it(rows, cell):
    refused, context = refusal(one_sheet(rows), ELAPSED)

    assert (refused, context["failure"], context["cell"]) == (
        "layout_workbook_invalid",
        "nul_character",
        cell,
    )
    assert "\x00" not in repr(context)
    assert safe_failure_message(refused, context) == (
        f"Cell {cell} holds a NUL character, which no stored text can."
    )


def test_a_merged_cell_above_the_header_belongs_to_its_top_left_cell():
    rows = [["Run 7", None], ["Time (h)", "pH"], [0, 7.0]]

    assert readings(read_ok(one_sheet(rows, merges=["A1:B1"]), ELAPSED)) == [
        (2, "pH", None, 0.0, None, 7.0)
    ]


def test_a_text_report_has_no_header():
    rows = [["Summary of run 7"], ["The culture grew well."], ["pH held near 7."]]

    code, context = refusal(one_sheet(rows), ELAPSED)

    assert (code, context["rows_searched"]) == ("layout_header_not_found", 3)


@pytest.mark.parametrize(
    ("rows", "repeated"),
    [
        ([["Time (h)", "pH"], [0, 7.0], [], ["Time (h)", "pH"], [0, 7.1]], [1, 4]),
        ([["Time (h)", "pH"], [0, 7.0], [None, "Time (h)", "pH"], [None, 0, 7.1]], [1, 3]),
        (
            [["Time (h)", "pH"], [0, 7.0], ["Time (h)", "pH", "x"], ["Time (h)", "pH"], [1, 7.1]],
            [1, 4],
        ),
    ],
    ids=["twice", "a_column_over", "beside_a_stray_cell"],
)
def test_a_header_at_more_than_one_row_refuses_naming_the_rows(rows, repeated):
    code, context = refusal(one_sheet(rows), ELAPSED)

    assert (code, context["sheet"], context["rows"], context["row_count"]) == (
        "layout_header_repeated",
        "Vessel 1",
        repeated,
        len(repeated),
    )


def test_a_grouped_header_whose_units_row_repeats_a_label_is_read_once():
    rows = [[None, "pH"], ["Time (h)", None], [None, "pH"], [0, 7.0], [1, 7.1]]
    layout = sheet_profile(
        ["Time (h)", "pH"], [HOURS, value()], header_rows=2, units="row_below_header"
    )

    result = read_ok(one_sheet(rows), layout)

    assert [(r[0], r[5]) for r in readings(result)] == [(3, 7.0), (4, 7.1)]


def test_a_sheet_the_workbook_does_not_hold_refuses():
    data = workbook({"Vessel 2": Sheet([["Time (h)", "pH"]]), "Notes": Sheet([[]])})

    code, context = refusal(data, ELAPSED)

    assert (code, context["sheets"]) == ("layout_sheet_not_found", ["Vessel 2", "Notes"])
    assert safe_failure_message(code, context) == (
        "The workbook has no worksheet named 'Vessel 1'."
    )


def test_a_chart_sheet_is_not_a_worksheet():
    data = one_sheet([["Time (h)", "pH"]])
    rels = part(data, "xl/_rels/workbook.xml.rels").replace(b"/worksheet", b"/chartsheet")

    code, context = refusal(with_part(data, "xl/_rels/workbook.xml.rels", rels), ELAPSED)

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

    code, context = refusal(data, ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", failure)


def test_a_file_that_is_not_a_zip_archive_refuses():
    code, context = refusal(b"Time (h),pH\n0,7\n", ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", "zip")


def test_a_workbook_without_its_workbook_part_refuses():
    data = with_part(one_sheet([["Time (h)", "pH"]]), "xl/workbook.xml", b"")
    renamed = data.replace(b"xl/workbook.xml", b"xl/notebook.xml")

    code, context = refusal(renamed, ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", "member_missing")


def test_a_workbook_with_two_parts_by_one_name_refuses():
    data = one_sheet([["Time (h)", "pH"]])
    twice = with_part(data, "XL/Workbook.xml", part(data, "xl/workbook.xml"))

    code, context = refusal(twice, ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", "member_duplicate")


def test_an_encrypted_sheet_part_refuses():
    data = one_sheet([["Time (h)", "pH"]])
    entry = data.rindex(SHEET.encode()) - 46
    assert data.startswith(b"PK\x01\x02", entry)
    flags = entry + 8
    encrypted = data[:flags] + bytes([data[flags] | 1]) + data[flags + 1 :]

    code, context = refusal(encrypted, ELAPSED)

    assert (code, context["failure"], context["member"]) == (
        "layout_workbook_invalid",
        "encrypted",
        SHEET,
    )


def test_a_sheet_whose_part_is_outside_the_workbook_refuses():
    data = one_sheet([["Time (h)", "pH"]])
    rels = part(data, "xl/_rels/workbook.xml.rels").replace(
        b'Target="worksheets/sheet1.xml"',
        b'Target="https://example.org/sheet1.xml" TargetMode="External"',
    )

    code, context = refusal(with_part(data, "xl/_rels/workbook.xml.rels", rels), ELAPSED)

    assert (code, context["failure"], context["sheet"]) == (
        "layout_workbook_invalid",
        "sheet_part",
        "Vessel 1",
    )


def test_a_header_is_found_past_a_partial_match_of_its_leading_cells():
    blank = {"role": "unread", "reason": "other"}
    layout = sheet_profile(["", "", "Time (h)", "pH"], [blank, blank, HOURS, value(2)])

    result = read_ok(
        one_sheet([[None, None, None, "Time (h)", "pH"], [None, None, None, 0, 7.0]]), layout
    )

    assert readings(result) == [(1, "pH", None, 0.0, None, 7.0)]
    assert result["raw_records"][0]["channel_descriptor"]["column"] == "E"


def test_a_differential_format_for_conditional_formatting_does_not_restyle_a_cell():
    data = one_sheet([["Timestamp", "pH"], [WALL("2026-03-01T08:00"), 7.0]])
    differential = b'<dxfs count="1"><dxf><numFmt numFmtId="164" formatCode="0%"/></dxf></dxfs>'
    styles = part(data, "xl/styles.xml").replace(b"</styleSheet>", differential + b"</styleSheet>")

    result = read_ok(with_part(data, "xl/styles.xml", styles), STAMP, BERLIN)

    assert readings(result) == [(1, "pH", None, 0.0, "2026-03-01T07:00:00+00:00", 7.0)]


def test_changed_clock_header_explains_the_unit_only_when_the_approved_header_is_absent():
    rows = [["Time (min)", "pH"]]
    code, detail = refusal(one_sheet([*rows, [30, 7]], left=1), ELAPSED)
    assert code == "layout_unit_conflict"
    assert "Cell 'Vessel 1'!B1, column 'Time (min)' uses minutes" in safe_failure_message(
        code, detail
    )
    result = read_ok(one_sheet([*rows, ["Time (h)", "pH"], [0.5, 7]], left=1), ELAPSED)
    assert result["raw_records"][0]["time_hours"] == 0.5
