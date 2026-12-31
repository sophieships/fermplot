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
    other = one_sheet([["Timestamp", "pH"], [serial, 7], [serial + 0.5, 6]], date1904=not epoch)
    assert execute(other, layout, timezone="UTC")["error_code"] == "layout_profile_invalid"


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


def test_a_named_utc_clock_keeps_its_instant_during_the_local_spring_gap():
    data = b"Date;Heure UTC;pH\n29/03/2026;01:30;6\n29/03/2026;02:30;7\n"
    layout = answer(propose(data), {})
    result = execute(data, layout, timezone="Europe/Berlin")
    assert [r["ts_utc"] for r in result["raw_records"]] == [
        datetime.fromisoformat("2026-03-29T01:30:00Z"),
        datetime.fromisoformat("2026-03-29T02:30:00Z"),
    ]


def test_an_offset_disambiguates_each_pass_through_the_autumn_fold():
    data = b"Ortszeit,pH\n2025-10-26 02:15:00+02:00,7\n2025-10-26 02:15:00+01:00,6\n"
    layout = answer(propose(data), {})
    result = execute(data, layout, timezone="Europe/Berlin")
    assert [r["time_hours"] for r in result["raw_records"]] == [0, 1]


@pytest.mark.parametrize("name", ["Laufzeit [h]", "Prozesszeit (h)", "Tid efter podning (timer)"])
def test_local_hour_headers_do_not_need_a_clock_choice(name):
    data = f"{name};pH\n0;7\n1,5;6\n".encode()
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["time_hours"] for r in result["raw_records"]] == [0, 1.5]


def test_an_unlabeled_time_axis_requires_the_scale():
    data = b"X_Dimension\tTime\tTime\nX_Value\tDO (%)\tpH\n0\t54\t7\n900\t45\t6\n"
    draft = propose(data)
    (question,) = draft.questions
    assert question.kind == "elapsed_unit"
    layout = answer(draft, {question.id: "s"})
    result = execute(data, layout, timezone=None)
    assert [r["time_hours"] for r in result["raw_records"]] == [0, 0, 0.25, 0.25]
