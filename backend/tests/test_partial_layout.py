from app.core.layout_profile.executor import execute
from app.core.layout_profile.proposal import answer
from app.core.layout_profile.proposer import propose
from tests.layout_profile_fixtures import HOURS, profile, timestamp, value
from tests.workbook_fixtures import Cell, one_sheet, sheet_profile


def test_partial_layout_keeps_siblings_and_groups_original_text():
    data = b"Time (h),pH,DO\n0,7,28\n1, note ,30\n,8,33\n2,6,32\n"
    draft = propose(data)
    assert draft.fields["columns.1"]["role"] == "value"
    layout = profile(["Time (h)", "pH", "DO"], [HOURS, value(), value()])
    result = execute(data, layout, timezone=None)
    assert [(r["row_index"], r["value_numeric"]) for r in result["raw_records"]] == [
        (1, 7),
        (1, 28),
        (2, None),
        (2, 30),
        (4, 6),
        (4, 32),
    ]
    accounting = result["metadata"]["accounting"]
    assert (accounting["rows_read"], accounting["rows_lost"]) == (3, 1)
    assert accounting["gap_intervals"] == {"pH": [(1, 2)], "DO": [(1, 2)]}
    comment, missing = accounting["omissions"]
    assert comment["items"] == [
        {"row": 3, "cell": "R3C2", "channel": "pH", "text": " note ", "time_text": "1"}
    ]
    assert (missing["code"], missing["count"]) == ("time_missing", 2)
    assert [item["text"] for item in missing["items"]] == ["8", "33"]


def test_most_rows_unreadable_refuses_even_with_many_blank_lines():
    layout = profile(["Time (h)", "pH"], [HOURS, value()])
    result = execute(b"Time (h),pH\n0,7\n,8\n\n\n\n2,error\n", layout, timezone=None)
    assert result["raw_records"] == []
    assert result["error_context"]["rows_lost"] == 2


def test_an_impossible_month_refuses_a_whole_column_of_plausible_swapped_dates():
    data = b"Date,pH\n10/05/2026 01:00,6\n11/05/2026 01:00,7\n13/05/2026 01:00,8\n"
    layout = profile(["Date", "pH"], [timestamp("mm/dd/yyyy hh:mm"), value()])
    result = execute(data, layout, timezone="UTC")
    assert result["raw_records"] == []
    assert (result["error_code"], result["error_context"]["row"]) == (
        "timestamp_calendar_invalid",
        4,
    )


def test_workbook_errors_and_uncached_formulas_leave_their_neighbors_intact():
    rows = [
        ["Time (h)", "pH", "DO"],
        [0, 7, Cell("#N/A", error=True)],
        [1, Cell(formula="7*2"), 35],
        [2, Cell("#DIV/0!", error=True), 33],
    ]
    layout = sheet_profile(["Time (h)", "pH", "DO"], [HOURS, value(), value()])
    result = execute(one_sheet(rows), layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, None, None, 35, None, 33]
    errors, formulas = result["metadata"]["accounting"]["omissions"]
    assert [(item["cell"], item["text"]) for item in errors["items"]] == [
        ("'Vessel 1'!C2", "#N/A"),
        ("'Vessel 1'!B4", "#DIV/0!"),
    ]
    assert formulas["items"][0]["text"] == "=7*2"


def test_flags_and_a_side_table_are_listed_beside_good_readings():
    data = b"Time (h),pH,Alarm,,Note,Amount\n0,7,True,,feed,2\n1,7.1,on,,salt,1\n"
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [record["value_numeric"] for record in result["raw_records"]] == [7, 7.1]
    flags, side = result["metadata"]["accounting"]["omissions"]
    assert [item["text"] for item in flags["items"]] == ["True", "on"]
    assert side["count"] == 4
