"""The layout proposer drafts a profile from a file's bytes and asks what the bytes leave open."""

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.proposal import answer
from app.core.layout_profile.proposer import propose
from app.core.layout_profile.refusal import LayoutRefusal
from tests.layout_profile_fixtures import (
    HOURS,
    PROTOTYPE,
    SERIES_KEY,
    file_outcome,
    profile,
    readings,
    score,
    stress_scores,
    timestamp,
    value,
)

IDENTIFIER = {"role": "identifier"}
UNREAD_TEXT = {"role": "unread", "reason": "text"}
UNREAD_OTHER = {"role": "unread", "reason": "other"}
GERMAN = "dd.mm.yyyy hh:mm:ss"
VESSELS = b"Time (h),Vessel,pH\n0,V1,7.0\n1,V1,7.1\n2,V1,7.2\n0,V2,7.0\n1,V2,7.1\n2,V2,7.2\n"
NESTED = (
    b"Time (h),Site,Vessel,pH\n"
    b"0,A,1,7.0\n1,A,1,7.1\n0,A,2,7.0\n1,A,2,7.1\n0,B,1,7.0\n1,B,1,7.1\n0,B,2,7.0\n1,B,2,7.1\n"
)


def _rows(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode()


def _german(first_day: int) -> bytes:
    days = range(first_day, first_day + 4)
    return _rows("timestamp,pH", *(f"{day:02d}.02.2024 10:00:00,7.{day % 10}" for day in days))


def _refusal(data: bytes, answers: dict[str, object]) -> LayoutRefusal:
    with pytest.raises(LayoutRefusal) as raised:
        answer(propose(data), answers)
    return raised.value


def test_no_stress_fixture_is_proposed_wrong_without_a_question() -> None:
    """Every fixture the prototype read is still read, and none is drafted wrong unasked."""
    outcomes = {name: file_outcome(scores) for name, scores in stress_scores().items()}
    read = {"right", "answered"}

    assert not {"missed", "silent"} & set(outcomes.values())
    assert {name for name, outcome in PROTOTYPE.items() if outcome in read} <= {
        name for name, outcome in outcomes.items() if outcome in read
    }


def test_a_cp1252_file_is_decoded_as_cp1252() -> None:
    """A file that is not UTF-8 but decodes as cp1252 keeps its header text."""
    data = "Time (h),Temperature (°C)\n0,30.0\n1,30.5\n2,31.0\n3,31.5\n".encode("cp1252")

    drafted = answer(propose(data), {})

    find = ["Time (h)", "Temperature (°C)"]
    assert drafted == profile(find, [HOURS, value()], encoding="cp1252")


def test_bytes_holding_nul_are_refused_as_not_text() -> None:
    """A binary file is refused before any table is looked for."""
    with pytest.raises(LayoutRefusal) as raised:
        propose(b"PK\x03\x04\x00\x00\x08\x00Time,pH\n")

    assert (raised.value.code, raised.value.context["reason"]) == ("layout_not_tabular", "nul")


def test_constant_text_is_listed_without_a_question() -> None:
    data = _rows("Time (h),Site,Operator,Batch,pH", "0,Basel,Ann,B7,7.0", "1,Basel,Ann,B7,7.1")
    draft = propose(data)
    assert answer(draft, {}).positions("unread") == [1, 2, 3]
    assert answer(draft, {"columns.3": "identifier"}).positions("identifier") == [3]
    changed = data.replace(b"1,Basel", b"1,Paris")
    assert (
        execute(changed, answer(draft, {}), timezone=None)["error_code"]
        == "layout_identifier_changed"
    )


def test_constant_channels_are_read_in_full():
    data = _rows("Time (h),T (°C),pH", "0,37.0,7", "1,37.0,7")
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [(r["column_name"], r["value_numeric"]) for r in result["raw_records"]] == [
        ("T (°C)", 37),
        ("pH", 7),
        ("T (°C)", 37),
        ("pH", 7),
    ]


def test_a_date_order_both_readings_fit_is_asked() -> None:
    """Days no later than 12 fit either order, so the order is asked."""
    proposal = propose(_german(1))
    (question,) = proposal.questions

    drafted = answer(proposal, {question.id: "day_first"})

    assert question.kind == "date_order"
    assert drafted == profile(["timestamp", "pH"], [timestamp(GERMAN), value()], units="none")


def test_a_day_past_12_settles_the_date_order() -> None:
    """A day only one order can read settles the order."""
    proposal = propose(_german(12))

    assert proposal.questions == ()
    assert proposal.fields["columns.0"] == timestamp(GERMAN)


def test_the_other_plausible_date_order_reads_the_same_file() -> None:
    data = _german(1)
    layout = answer(propose(data), {"q1": "month_first"})
    result = execute(data, layout, timezone="UTC")
    stamp = result["raw_records"][0]["ts_utc"]
    assert stamp is not None and stamp.isoformat() == "2024-01-02T10:00:00+00:00"


def test_an_elapsed_column_with_no_unit_asks_its_unit() -> None:
    """A time column of numbers that names no unit is asked its unit."""
    proposal = propose(_rows("Time,pH", "0,7.0", "30,7.1", "60,7.2", "90,7.1"))
    (question,) = proposal.questions

    drafted = answer(proposal, {question.id: "min"})

    minutes = {"role": "time", "time": {"kind": "elapsed", "unit": "min"}}
    assert question.kind == "elapsed_unit"
    assert drafted == profile(["Time", "pH"], [minutes, value()], units="none")


def test_a_restarting_clock_offers_each_series_of_the_column_that_explains_it() -> None:
    """The key column that splits a restart is offered with each of its series."""
    proposal = propose(VESSELS)
    (question,) = proposal.questions

    drafted = answer(proposal, {question.id: "1:V2"})

    offered = {option.id: option.explains for option in question.options}
    assert offered == {"1:V1": 1, "1:V2": 1, "none": 0}
    find = ["Time (h)", "Vessel", "pH"]
    assert drafted == profile(find, [HOURS, SERIES_KEY, value()], series="V2")


def test_a_site_and_a_vessel_together_separate_the_restarts() -> None:
    draft = propose(NESTED)
    (question,) = draft.questions
    assert [o.label for o in question.options] == [
        "Site + Vessel = A · 1",
        "Site + Vessel = A · 2",
        "Site + Vessel = B · 1",
        "Site + Vessel = B · 2",
    ]
    result = execute(NESTED, answer(draft, {question.id: "group2"}), timezone=None)
    assert [r["row_index"] for r in result["raw_records"]] == [5, 6]


def test_late_fraction_rules_out_grouping_beyond_the_displayed_evidence() -> None:
    proposal = propose(_rows("Time (h),pH", "0,7.123", "1,7.234", "2,7.345", "3,7.45"))

    assert proposal.fields["number.decimal"] == "."
    assert [cell.text for cell in proposal.evidence["number.decimal"]] == [
        "7.123",
        "7.234",
        "7.345",
    ]


def test_mixed_decimal_separators_ask_and_each_answer_reads_its_columns() -> None:
    """Comma and point numbers in one file ask the decimal; each answer drops the other kind."""
    data = _rows("Time (h);pH;DO (%)", "0;7,0;40.5", "1;7,1;41.5", "2;7,2;42.5", "3;7,1;43.5")
    proposal = propose(data)
    (question,) = proposal.questions

    comma = answer(proposal, {question.id: ","})
    point = answer(proposal, {question.id: "."})

    find = ["Time (h)", "pH", "DO (%)"]
    fields = {"delimiter": "semicolon"}
    assert question.kind == "decimal"
    assert comma == profile(find, [HOURS, value(), UNREAD_TEXT], decimal=",", **fields)
    assert point == profile(find, [HOURS, UNREAD_TEXT, value()], **fields)


def test_a_column_mixing_time_encodings_is_asked_with_the_cells_each_reads() -> None:
    """A time column of numbers and h:mm:ss is asked, each encoding with the cells it fits."""
    proposal = propose(_rows("Time,pH", "0.5,7.0", "1.0,7.1", "01:30:00,7.2", "02:00:00,7.1"))
    question = proposal.questions[0]

    offered = {option.id: option.explains for option in question.options}

    assert question.kind == "time_encoding"
    assert (offered["elapsed_hms"], offered["number"]) == (2, 2)


def test_a_numeric_column_named_like_a_tag_is_read_as_its_channel() -> None:
    """A column of numbers with a unit is a channel, whatever its header names."""
    data = _rows("Time (h),Signal (mV),Temperature (C)", "0,120.0,30.0", "1,121.0,30.1")
    proposal = propose(data)

    result = execute(data, answer(proposal, {}), timezone="UTC")

    assert proposal.questions == ()
    assert {(r[1], r[2]) for r in readings(result)} == {
        ("Signal (mV)", "mV"),
        ("Temperature (C)", "C"),
    }


@pytest.mark.parametrize("tag", ["Measurement", "Comment"])
def test_a_long_table_whose_tag_header_is_unknown_asks_its_shape(tag: str) -> None:
    """Text beside one value column may name each row's channel, whatever its header."""
    data = _rows(f"Time (h),{tag},Value,Unit", "0,Glucose,1.0,g/L", "1,Lactate,2.0,mmol/L")
    proposal = propose(data)
    shape = next(question for question in proposal.questions if question.kind == "shape")
    answers = {q.id: "1:2" if q is shape else "none" for q in proposal.questions}

    result = execute(data, answer(proposal, answers), timezone="UTC")

    assert readings(result) == [
        (1, "Glucose", "g/L", 0.0, None, 1.0),
        (2, "Lactate", "mmol/L", 1.0, None, 2.0),
    ]


@pytest.mark.parametrize("key", ["Vessel", "Unit"])
def test_a_text_column_that_changes_asks_the_series_without_a_restart(key: str) -> None:
    """Vessels written one after another, on a clock that never restarts, are asked."""
    data = _rows(f"Time (h),{key},pH", "0,V1,7.0", "1,V1,7.1", "2,V2,8.0", "3,V2,8.1")
    proposal = propose(data)
    (question,) = proposal.questions

    first = execute(data, answer(proposal, {question.id: "1:V1"}), timezone="UTC")
    merged = execute(data, answer(proposal, {question.id: "none"}), timezone="UTC")

    assert question.kind == "series"
    assert [r[5] for r in readings(first)] == [7.0, 7.1]
    assert [r[5] for r in readings(merged)] == [7.0, 7.1, 8.0, 8.1]


def test_a_long_table_unit_column_that_never_changes_keeps_its_role() -> None:
    """A constant unit column beside a changing tag and one value column is the unit column."""
    data = _rows("Time (h),Parameter,Value,Unit", "0,Glucose,1.0,mg/L", "1,Lactate,2.0,mg/L")
    proposal = propose(data)

    result = execute(data, answer(proposal, {}), timezone="UTC")

    assert proposal.questions == ()
    assert [(r[1], r[2]) for r in readings(result)] == [("Glucose", "mg/L"), ("Lactate", "mg/L")]


@pytest.mark.parametrize(
    ("header", "cells", "wide", "long"),
    [
        ("Time (h),Parameter,Value", ["pH,7.0", "pH,7.1"], ("Value", None), ("pH", None)),
        (
            "Time (h),Signal quality,Value (mV),Unit",
            ["Good,120.0,mV", "Good,121.0,mV"],
            ("Value (mV)", "mV"),
            ("Good", "mV"),
        ),
    ],
    ids=["tag", "status beside a unit column"],
)
def test_a_tag_column_that_never_changes_asks_the_shape(
    header: str, cells: list[str], wide: tuple[str, str | None], long: tuple[str, str | None]
) -> None:
    """A column named like a tag that holds one value could as well be a status or identifier."""
    data = _rows(header, *(f"{hour},{row}" for hour, row in enumerate(cells)))
    proposal = propose(data)
    (question,) = proposal.questions

    def read(option: str) -> set[tuple[str, str | None]]:
        result = execute(data, answer(proposal, {question.id: option}), timezone="UTC")
        return {(r[1], r[2]) for r in readings(result)}

    assert question.kind == "shape"
    assert (read("wide"), read("1:2")) == ({wide}, {long})


@pytest.mark.parametrize(
    ("header", "cells", "wide"),
    [
        (
            "Time (h),Parameter,Value (mg/L),Unit",
            ["Glucose,1.0,mg/L", "Lactate,2.0,"],
            {("Value (mg/L)", "mg/L")},
        ),
        (
            "Time (h),Parameter,Value,Temperature (C),Unit",
            ["pH,7.0,30.0,1", "DO,8.0,30.1,%"],
            {("Value", None), ("Temperature (C)", "C")},
        ),
    ],
    ids=["unit in the value header", "second number column"],
)
def test_a_long_table_its_numbers_do_not_confirm_asks_the_shape(
    header: str, cells: list[str], wide: set[tuple[str, str | None]]
) -> None:
    """A unit in the value header, or a second number column, leaves the long table open."""
    data = _rows(header, *(f"{hour},{row}" for hour, row in enumerate(cells)))
    proposal = propose(data)
    (question,) = proposal.questions

    result = execute(data, answer(proposal, {question.id: "wide"}), timezone="UTC")

    assert question.kind == "shape"
    assert {(r[1], r[2]) for r in readings(result)} == wide


@pytest.mark.parametrize(
    ("header", "cells", "column", "channel"),
    [
        ("Time (h),Channel,pH", ["2,7.0", "2,7.1", "2,7.2"], 1, "pH"),
        ("Time (h),Temperature,Unit", ["30.0,degC", "30.1,degC", "30.2,degC"], 2, "Temperature"),
    ],
    ids=["number named like a tag", "unit column beside no tag"],
)
def test_only_numeric_constants_offer_a_measurement_choice(
    header: str, cells: list[str], column: int, channel: str
) -> None:

    data = _rows(header, *(f"{hour},{row}" for hour, row in enumerate(cells)))
    proposal = propose(data)
    layout = answer(proposal, {q.id: "identifier" for q in proposal.questions})
    result = execute(data, layout, timezone="UTC")

    assert layout.columns[column].role == ("identifier" if column == 1 else "unread")
    assert [r[1] for r in readings(result)] == [channel] * 3


def test_a_long_table_with_its_unit_in_the_value_header_is_refused_long() -> None:
    """Grammar 1 reads a long table's units only from a unit column, so that reading refuses."""
    data = _rows("Time (h),Parameter,Value (mg/L)", "0,Glucose,1.0", "1,Lactate,2.0")
    (question,) = propose(data).questions

    refusal = _refusal(data, {question.id: "1:2"})

    assert question.kind == "shape"
    assert refusal.code == "layout_answer_unreadable"


def test_a_clock_from_midnight_asks_whether_it_is_the_time_of_day() -> None:
    """h:mm:ss under 24 hours fits a time of day as well as elapsed time, so it is asked."""
    data = _rows("Time of day,pH", "00:00:00,7.0", "01:00:00,7.1", "02:00:00,7.2")
    proposal = propose(data)
    (question,) = proposal.questions

    elapsed = execute(data, answer(proposal, {question.id: "elapsed_hms"}), timezone="UTC")

    assert question.kind == "time_encoding"
    assert [r[3] for r in readings(elapsed)] == [0.0, 1.0, 2.0]
    assert _refusal(data, {question.id: "time_of_day"}).code == "layout_answer_unreadable"


@pytest.mark.parametrize(
    "data",
    [
        b"Time (h),pH\n" + b"1" * 5000 + b":00:00,7.0\n" + b"2" * 5000 + b":00:00,7.1\n",
        b"Time (h),pH\n" + b"9" * 309 + b":00:00,7.0\n" + b"9" * 310 + b":00:00,7.1\n",
        b"Time (d),pH\n0,7.0\n1e308,7.1\n",
    ],
    ids=["hours past the integer limit", "hours past a float", "days past a float"],
)
def test_times_no_number_holds_are_asked_not_raised(data: bytes) -> None:
    """A time column whose cells hold no number of hours is asked, and no answer reads it."""
    proposal = propose(data)
    time, clock = proposal.questions

    refusals = [_refusal(data, {time.id: o.id, clock.id: "none"}) for o in time.options]

    assert (time.kind, time.columns, clock.kind) == ("time_encoding", (0,), "time_column")
    assert {refusal.code for refusal in refusals} == {"layout_answer_unreadable"}


def test_a_question_whose_answers_miss_the_answer_profile_is_scored_missed() -> None:
    """A file with an answer profile is right or answered; a question elsewhere is not enough."""
    data = _rows("Time (h),Site,pH,DO (%)", "0,10,7.0,40", "1,10,7.1,41", "2,10,7.2,42")
    find = ["Time (h)", "Site", "pH", "DO (%)"]
    target = profile(find, [HOURS, IDENTIFIER, value(), UNREAD_OTHER])

    outcome = score(propose(data), target).outcome
    refused = score(LayoutRefusal("layout_not_tabular", "No table", {}), target).outcome

    assert (outcome, refused) == ("missed", "missed")


@pytest.mark.parametrize(
    ("answers", "code"),
    [
        ({}, "layout_answer_invalid"),
        ({"q1": "V3"}, "layout_answer_invalid"),
        ({"q1": "1:V1", "q9": "none"}, "layout_answer_invalid"),
        ({"q1": "none"}, "layout_answer_unreadable"),
    ],
    ids=["unanswered", "unknown option", "unknown question", "unreadable option"],
)
def test_an_answer_that_settles_nothing_is_refused(answers: dict[str, object], code: str) -> None:
    """An unanswered question, an unknown id or an option with no profile is refused."""
    assert _refusal(VESSELS, answers).code == code


def test_a_header_row_drafts_a_file_the_sniffer_finds_no_header_in() -> None:
    """A chosen header row is read as the header; a blank one is refused."""
    data = b"Run,7\nTime (h),pH\n0,7.0\n1,7.1\n2,7.2\n3,7.1\n"

    with pytest.raises(LayoutRefusal) as sniffed:
        propose(data)
    with pytest.raises(LayoutRefusal) as blank:
        propose(b"Time (h),pH\n0,7.0\n\n1,7.1\n", header_row=3)

    assert sniffed.value.code == "layout_not_tabular"
    assert propose(data, header_row=2).fields["header.find"] == ["Time (h)", "pH"]
    assert (blank.value.code, blank.value.context) == (
        "layout_header_row_out_of_range",
        {"header_row": 3, "rows": 4},
    )


def test_clock_groups_mixing_timestamps_and_hours_offer_each_frame_of_clocks() -> None:
    """Each value column follows the clock of the chosen frame nearest before it."""
    data = _rows(
        "Timestamp,Time (h),pH,Timestamp,Time (h),DO (%)",
        *(
            f"2026-11-01T{h:02d}:00:00,{h},7.{h},2026-11-01T{h:02d}:30:00,{h}.5,4{h}"
            for h in range(4)
        ),
    )
    proposal = propose(data)
    question = proposal.questions[0]

    elapsed = execute(data, answer(proposal, {question.id: "elapsed"}), timezone="UTC")
    stamped = execute(data, answer(proposal, {question.id: "timestamp"}), timezone="UTC")

    assert (question.kind, [o.id for o in question.options]) == (
        "time_column",
        ["0", "1", "3", "4", "elapsed", "timestamp"],
    )
    assert readings(elapsed)[:2] == [
        (1, "pH", None, 0.0, None, 7.0),
        (1, "DO (%)", "%", 0.5, None, 40.0),
    ]
    assert [reading[4] for reading in readings(stamped)[:2]] == [
        "2026-11-01T00:00:00+00:00",
        "2026-11-01T00:30:00+00:00",
    ]


def test_a_clock_that_times_another_row_keeps_the_question_about_an_untimed_one():
    lines = [
        "Sample,Vessel,Time (h),Time (min),pH,Elapsed (h),Temperature (C)",
        "S1,Run1,0,0,7.1,0,21.1",
        "S2,Run1,1,60,7.2,1,21.2",
        "Feed,Run1,,,,,99.9",
        "OtherFeed,Run2,,,8.3,4,21.4",
        "S3,Run1,2,120,7.4,2,21.5",
        "S4,Run2,5,300,7.5,5,21.6",
    ]
    proposal = propose("\n".join([*lines, ""]).encode())

    unread = [q.options[0].sets for q in proposal.questions if q.kind == "unread_rows"]

    assert unread == [{"unread_rows": {"column": 0, "texts": ["Feed"]}}]
