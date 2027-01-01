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
        ("02/03/2024", "13/03/2024", "2024-03-02T00:05:00+00:00"),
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


@pytest.mark.parametrize(("epoch", "serial"), [(False, 36526), (True, 35064)])
def test_plain_excel_serial_takes_its_epoch_from_the_book(epoch, serial):
    data = one_sheet([["Timestamp", "pH"], [serial, 7], [serial + 0.5, 6]], date1904=epoch)
    draft = propose_workbook(data, survey_workbook(data)).proposal
    layout = answer(draft, {})
    first, last = execute(data, layout, timezone="UTC")["raw_records"]
    assert first["ts_utc"] == datetime.fromisoformat("2000-01-01T00:00:00+00:00")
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


@pytest.mark.parametrize("clock", ["Elapsed (h),0:00,26:30", "Days,0,1.5"])
def test_elapsed_clocks_cross_midnight(clock):
    name, start, end = clock.split(",")
    data = f"{name},pH\n{start},6\n{end},7\n".encode()
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert result["raw_records"][1]["time_hours"] == (26.5 if name == "Elapsed (h)" else 36)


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


@pytest.mark.parametrize("name", ["Date", "Kalibriert am"])
def test_date_only_means_midnight(name):
    day = "2026-05-10" if name == "Date" else "10.05.2026"
    data = f"{name},pH\n{day},7\n".encode()
    draft = propose(data)
    layout = answer(draft, {q.id: "day_first" for q in draft.questions})
    (record,) = execute(data, layout, timezone="UTC")["raw_records"]
    assert record["ts_utc"] == datetime.fromisoformat("2026-05-10T00:00:00Z")


def test_short_year_first_is_a_real_alternative_to_day_first():
    data = b"Timestamp,pH\n26-05-10 08:00,7\n"
    draft = propose(data)
    (q,) = draft.questions
    assert [opt.id for opt in q.options] == ["day_first", "year_first"]
    stamps = [
        execute(data, answer(draft, {q.id: opt.id}), timezone="UTC")["raw_records"][0]["ts_utc"]
        for opt in q.options
    ]
    assert stamps == [
        datetime.fromisoformat("2010-05-26T08:00Z"),
        datetime.fromisoformat("2026-05-10T08:00Z"),
    ]


def test_two_part_clock_follows_a_declared_unit_or_asks():
    data = b"Time [mm:ss],pH\n00:30,7\n12:30,7.1\n25:00,7.2\n40:00,7.3\n"
    rows = execute(data, answer(propose(data), {}), timezone=None)["raw_records"]
    assert [r["time_hours"] for r in rows] == pytest.approx(
        [30 / 3600, 750 / 3600, 25 / 60, 40 / 60]
    )
    (q,) = propose(data.replace(b" [mm:ss]", b"")).questions
    assert [opt.label for opt in q.options] == ["Hours and minutes", "Minutes and seconds"]


@pytest.mark.parametrize("numbers", [[1, 2, 3, 4], [120, 180, 240]])
def test_small_numeric_clocks_need_a_unit(numbers):
    data = one_sheet([["Timestamp", "pH"], *[[n, 7 + n / 1000] for n in numbers]])
    draft = propose_workbook(data, survey_workbook(data)).proposal
    (q,) = draft.questions
    assert q.kind == "elapsed_unit"
    rows = execute(data, answer(draft, {q.id: "min"}), timezone=None)["raw_records"]
    assert rows[0]["ts_utc"] is None


@pytest.mark.parametrize(
    ("header", "encoding"),
    [("Datum;Zeit", "cp1252"), ("Dato;Tid", "utf-16"), ("Date;Heure UTC", "cp1252")],
)
def test_localized_export_with_preamble_and_split_clock(header, encoding):
    data = f"Mesuré à 37 °C\n{header};pH\n23/06/2025;07:03:00;7,2\n".encode(encoding)
    layout = answer(propose(data), {})
    (row,) = execute(data, layout, timezone="UTC")["raw_records"]
    assert row["ts_utc"] == datetime.fromisoformat("2025-06-23T07:03:00Z")
    assert row["value_numeric"] == 7.2


@pytest.mark.parametrize("header", ["day", "día", "Tag", "jour"])
def test_local_day_counts_are_in_days(header):
    data = f"{header};pH\n0;7\n1,5;7,2\n".encode()
    assert (
        execute(data, answer(propose(data), {}), timezone=None)["raw_records"][1]["time_hours"]
        == 36
    )


@pytest.mark.parametrize(("choice", "second"), [("elapsed_hms", 0.5), ("elapsed_ms", 1 / 120)])
def test_mixed_clock_widths_require_review_before_reusing_a_layout(choice, second):
    data = b"Time,pH\n0:00,7\n0:30,7.1\n1:00:00,7.2\n1:30:00,7.3\n"
    draft = propose(data)
    (q,) = draft.questions
    rows = execute(data, answer(draft, {q.id: choice}), timezone=None)["raw_records"]
    assert [r["time_hours"] for r in rows] == pytest.approx([0, second, 1, 1.5])
    old = propose(data.replace(b"0:30,", b"0:30:00,"))
    layout = answer(old, {old.questions[0].id: "elapsed_hms"})
    assert execute(data, layout, timezone=None)["error_code"] == "layout_elapsed_hms_invalid"


@pytest.mark.parametrize(
    ("heading", "scale"), [("Timestamp (s)", 1), ("Time (s)", 1), ("time", 1000)]
)
def test_magnitude_identifies_unix_time_in_seconds_or_milliseconds(heading, scale):
    data = f"{heading},pH\n{1767139200 * scale},7\n{1767139260 * scale},7.1\n".encode()
    rows = execute(data, answer(propose(data), {}), timezone="Europe/Berlin")["raw_records"]
    assert [r["ts_utc"] for r in rows] == [
        datetime.fromisoformat("2025-12-31T00:00:00Z"),
        datetime.fromisoformat("2025-12-31T00:01:00Z"),
    ]


def test_csv_serial_dates_offer_the_excel_epoch_before_elapsed_units():
    data = b"Date,pH\n45000.5,7\n45001,7.1\n45002,7.2\n"
    draft = propose(data)
    (q,) = draft.questions
    assert q.options[0].label == "Excel date number"
    layout = answer(draft, {q.id: q.options[0].id})
    rows = execute(data, layout, timezone="UTC")["raw_records"]
    assert rows[0]["ts_utc"] == datetime.fromisoformat("2023-03-15T12:00:00Z")


@pytest.mark.parametrize(
    "header",
    ["IVCD (10^6 cell day/mL)", "Productivity (g/L/hour)", "Rate [g/(L day)]", "Day 3", "mL/day"],
)
def test_a_time_word_in_a_measured_unit_does_not_start_a_new_clock(header):
    data = f"Time (h),{header},Diameter (um)\n0,0.5,15\n24,0.9,16\n".encode()
    records = execute(data, answer(propose(data), {}), timezone="UTC")["raw_records"]
    assert [(row["time_hours"], row["value_numeric"]) for row in records] == [
        (0, 0.5),
        (0, 15),
        (24, 0.9),
        (24, 16),
    ]


@pytest.mark.parametrize("header", ["Culture day", "Age (days)", "Days post inoculation", "Tag"])
def test_a_day_column_is_the_clock(header):
    data = f"{header},pH\n0,7\n1.5,6.8\n".encode()
    records = execute(data, answer(propose(data), {}), timezone="UTC")["raw_records"]
    assert [row["time_hours"] for row in records] == [0, 36]


@pytest.mark.parametrize("name", ["Draws to date (mL)", "Update count", "Clockwise RPM"])
def test_incidental_clock_terms_leave_measurements_intact(name):
    data = f"Time (h),{name}\n0,2\n1,4".encode()
    records = execute(data, answer(propose(data), {}), timezone=None)["raw_records"]
    assert [(r["time_hours"], r["value_numeric"]) for r in records] == [(0, 2), (1, 4)]


def test_explicit_elapsed_clock_does_not_need_a_time_of_day_choice():
    data = b"Elapsed,DO (%)\n00:10:00,22\n00:30:00,30"
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert result["raw_records"][1]["time_hours"] == 0.5


def test_equivalent_clocks_are_editable_but_conflicting_clocks_require_a_choice():
    data = b"Time (h),Time (min),pH\n0,0,6\n1,60,7"
    draft = propose(data)
    assert answer(draft, {}).positions("time") == [0]
    assert answer(draft, {"clock": "1"}).positions("time") == [1]
    assert [q.kind for q in propose(data.replace(b"60", b"45")).questions] == ["time_column"]
