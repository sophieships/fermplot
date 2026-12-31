from datetime import date, datetime, time

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.proposal import answer
from app.core.layout_profile.proposer import propose
from app.core.layout_profile.workbook_proposer import propose_workbook
from app.core.layout_profile.workbook_survey import survey_workbook
from tests.workbook_fixtures import one_sheet


@pytest.mark.parametrize(
    ("first", "last", "instant"),
    [
        ("02/03/24", "13/03/24", "2024-03-02T00:05:00+00:00"),
        ("02-03-24", "02-13-24", "2024-02-03T00:05:00+00:00"),
    ],
)
def test_one_later_date_settles_the_column_and_the_twelve_hour_clock(first, last, instant):
    data = f"Timestamp,pH\n{first} 12:05 AM,6\n{last} 12:05 PM,7\n".encode()
    layout = answer(propose(data), {})
    result = execute(data, layout, timezone="UTC")
    early, late = result["raw_records"]
    assert early["ts_utc"] == datetime.fromisoformat(instant)
    assert late["ts_utc"] is not None and late["ts_utc"].hour == 12


def test_paired_columns_ask_once_and_both_answers_read_real_dates():
    data = b"Date,Time,pH\n02/03/24,11:30 AM,6\n02/03/24,01:30 PM,7\n"
    proposal = propose(data)
    (question,) = proposal.questions
    assert question.kind == "date_order"
    assert question.evidence[0].text == "02/03/24 11:30 AM"
    for choice, date_text in [("day_first", "2024-03-02"), ("month_first", "2024-02-03")]:
        layout = answer(proposal, {question.id: choice})
        result = execute(data, layout, timezone="UTC")
        first, last = result["raw_records"]
        assert first["ts_utc"] == datetime.fromisoformat(f"{date_text}T11:30:00+00:00")
        assert last["time_hours"] == 2


@pytest.mark.parametrize(("epoch", "serial"), [(False, 25569), (True, 24107)])
def test_plain_excel_serial_takes_its_epoch_from_the_book(epoch, serial):
    data = one_sheet([["Timestamp", "pH"], [serial, 7], [serial + 0.5, 6]], date1904=epoch)
    draft = propose_workbook(data, survey_workbook(data)).proposal
    layout = answer(draft, {})
    first, last = execute(data, layout, timezone="UTC")["raw_records"]
    assert first["ts_utc"] == datetime.fromisoformat("1970-01-01T00:00:00+00:00")
    assert last["time_hours"] == 12


def test_typed_date_with_a_separate_clock_keeps_its_minutes():
    rows = [
        ["Date", "Time", "pH"],
        [date(2024, 6, 5), time(11, 30), 6],
        [date(2024, 6, 5), time(12, 15), 7],
    ]
    data = one_sheet(rows)
    draft = propose_workbook(data, survey_workbook(data)).proposal
    layout = answer(draft, {})
    first, last = execute(data, layout, timezone="UTC")["raw_records"]
    assert first["ts_utc"] == datetime.fromisoformat("2024-06-05T11:30:00+00:00")
    assert last["time_hours"] == 0.75


@pytest.mark.parametrize("clock", ["Elapsed,0:00,26:30", "Days,0,1.5"])
def test_elapsed_clocks_cross_midnight(clock):
    name, start, end = clock.split(",")
    data = f"{name},pH\n{start},6\n{end},7\n".encode()
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert result["raw_records"][1]["time_hours"] == (26.5 if name == "Elapsed" else 36)


def test_one_malformed_time_is_reported_without_losing_the_clock():
    data = b"Time (h),pH\n0,7\noffline,8\n2,6\n"
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 6]
    (group,) = result["metadata"]["accounting"]["omissions"]
    assert group["items"][0]["time_text"] == "offline"
