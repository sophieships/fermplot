from datetime import datetime, timedelta
from io import BytesIO

import pytest
from openpyxl import Workbook

from app.services.ingestion_failure_messages import safe_failure_message
from tests.layout_profile_fixtures import SERIES_KEY, TAG, labelled, timestamp, value
from tests.workbook_fixtures import DATETIME, Cell, one_sheet, read_ok, refusal, sheet_profile

HEADER = ["Timestamp", "pH"]
PROFILE = sheet_profile(HEADER, [timestamp(), value()])
START = datetime.fromisoformat("2026-01-08T10:15")


def _at(micros):
    return START + timedelta(microseconds=micros)


@pytest.mark.parametrize("date1904", [False, True])
def test_one_millisecond_steps_do_not_trigger_a_precision_note(date1904):
    data = one_sheet([HEADER, [_at(0), 7], [_at(1000), 7.1], [_at(2000), 7.2]], date1904=date1904)
    result = read_ok(data, PROFILE, "UTC")

    assert result["metadata"]["accounting"].get("excel_time_rows") is None


def test_whole_millisecond_dates_remain_quiet_after_openpyxl_writes_them():
    book = Workbook()
    sheet = book.active
    sheet.title = "Vessel 1"
    sheet.append(HEADER)
    for index in range(40):
        sheet.append([_at(index * 1000), 7])
    data = BytesIO()
    book.save(data)

    result = read_ok(data.getvalue(), PROFILE, "UTC")

    assert result["metadata"]["accounting"].get("excel_time_rows") is None


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (46030.4270833681, 46030.4270833796),
        (46030.42708343751, 46030.42708344907),
        (46030.4270834491, 46030.4270834606),
    ],
    ids=["whole-ms", "unix-seconds-16-digits", "decimal-15-digits"],
)
def test_a_shortened_decimal_export_of_an_exact_step_stays_quiet(start, end):
    data = one_sheet([HEADER, [Cell(start, DATETIME), 7], [Cell(end, DATETIME), 7]])
    result = read_ok(data, PROFILE, "UTC")

    assert result["metadata"]["accounting"].get("excel_time_rows") is None


@pytest.mark.parametrize(
    ("date1904", "start", "end"),
    [
        (False, 32150.427084699077, 32150.427084710645),
        (False, 1835.42708339121, 1835.42708340278),
        (True, 373.427083356484, 373.427083368057),
    ],
)
def test_exact_millisecond_steps_converted_from_negative_unix_times(date1904, start, end):
    data = one_sheet(
        [HEADER, [Cell(start, DATETIME), 7], [Cell(end, DATETIME), 7.1]], date1904=date1904
    )
    result = read_ok(data, PROFILE, "UTC")
    first, second = result["raw_records"]
    assert second["ts_utc"] - first["ts_utc"] == timedelta(milliseconds=1)
    assert result["metadata"]["accounting"].get("excel_time_rows") is None


@pytest.mark.parametrize(("start", "end"), [(0, 995), (200, 1199)])
def test_a_resolvable_near_millisecond_step_still_names_the_rows(start, end):
    result = read_ok(one_sheet([HEADER, [_at(start), 7], [_at(end), 7.1]]), PROFILE, "UTC")

    assert result["metadata"]["accounting"]["excel_time_rows"] == (2, 3)


def test_an_identical_excel_date_has_the_ordinary_duplicate_message():
    data = one_sheet([HEADER, [_at(100), 7], [_at(100), 7.1]])
    code, detail = refusal(data, PROFILE, "UTC")

    assert code == "duplicate_timestamp"
    assert safe_failure_message(code, detail) == (
        "Cell 'Vessel 1'!B3, column 'pH': a second reading of 'pH' at "
        "2026-01-08T10:15:00+00:00, after row 2."
    )


def test_dates_just_inside_the_same_rounding_boundary_explain_the_duplicate():
    data = one_sheet(
        [
            HEADER,
            [Cell(46030.000000005784, DATETIME), 7],
            [Cell(46030.00000001735, DATETIME), 7.1],
        ]
    )
    code, detail = refusal(data, PROFILE, "UTC")

    assert code == "duplicate_timestamp"
    assert "rows 2 and 3 are less than 1 millisecond apart" in safe_failure_message(code, detail)


def test_only_selected_dates_with_readings_count_in_a_grouped_header():
    layout = sheet_profile(
        ["A / Time", "A / pH", "B / Time", "B / pH"],
        [timestamp(), labelled("A"), timestamp(), labelled("B", 2)],
        header_rows=2,
        series="B",
    )
    data = one_sheet(
        [
            ["A", None, "B", None],
            ["Time", "pH", "Time", "pH"],
            [_at(0), 7, _at(0), 7],
            [_at(200), 7, _at(600), None],
            [_at(400), 7, _at(2000), 7],
            [_at(600), 7, _at(2600), 7],
            [_at(800), 7, _at(3501), 7],
        ],
        merges=["A1:B1", "C1:D1"],
    )
    result = read_ok(data, layout, "UTC")

    assert result["metadata"]["accounting"]["excel_time_rows"] == (5, 6)


def test_text_and_unselected_dates_do_not_trigger_an_excel_note():
    header = ["Vessel", "Time", "pH", "Comment"]
    layout = sheet_profile(
        header,
        [SERIES_KEY, timestamp(), value(1), {"role": "unread", "reason": "comment"}],
        series="A",
    )
    data = one_sheet(
        [
            header,
            ["A", _at(0), 7, _at(0)],
            ["B", _at(700), 7, _at(700)],
            ["A", _at(700).isoformat(), 7, _at(750)],
            ["A", _at(800).isoformat(), 7, _at(800)],
            ["A", _at(1000), 7, _at(1000)],
        ]
    )
    result = read_ok(data, layout, "UTC")

    assert result["metadata"]["accounting"].get("excel_time_rows") is None
    assert [r["ts_utc"].microsecond for r in result["raw_records"]] == [0, 700, 800, 1000]


def test_rounding_names_the_rows_of_the_duplicate_channel_after_an_earlier_close_pair():
    header = ["Time", "Tag", "Value"]
    layout = sheet_profile(header, [timestamp(), TAG, value()], shape="long", units="none")
    data = one_sheet(
        [
            header,
            [_at(0), "pH", 7],
            [_at(700), "pH", 7],
            [_at(2000), "pH", 7],
            [_at(2100), "DO", 80],
            [_at(2200), "pH", 7],
        ],
        left=2,
        top=4,
    )
    code, detail = refusal(data, layout, "UTC")

    assert code == "duplicate_timestamp"
    assert (detail["previous_row"], detail["row"]) == (8, 10)
    message = safe_failure_message(code, detail)
    assert "rows 8 and 10" in message
    assert "round to the same time for 'pH'" in message
