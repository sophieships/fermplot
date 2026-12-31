"""Rows a workbook holds past its drafted table, which the executor reads, left unread (#2360)."""

from datetime import UTC, date, datetime, timedelta
from itertools import product

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.proposal import Proposal, answer
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.workbook_proposer import propose_workbook
from app.core.layout_profile.workbook_survey import survey_workbook
from tests.layout_profile_fixtures import HOURS, value
from tests.workbook_fixtures import Cell, one_sheet

TEXT = {"role": "unread", "reason": "text"}
NOTE = {"role": "unread", "reason": "comment"}
STAMP = {"role": "time", "time": {"kind": "timestamp", "format": "iso8601"}}
UNREADABLE = "layout_answer_unreadable"
FEED_HEADER = ["Strain", "Sample", "Time (h)", "Glucose (g/L)", "Ethanol (g/L)", "Comment", "Note"]
FEED_ROWS = [
    ["BC12", "BC12_1", 0, 40.1, 0],
    ["BC12", "BC12_2", 24, 30.5, 4.2],
    ["BC12", "BC12_3", 48, 35, 8.1],
    ["BC12", "BC12_4", 72, 20.2, 12.5],
    [None, "BC12_Feed", None, 400, None, "fed 50 mL", "pump 2"],
    ["BC12", "BC12_5", 96, 15.1, 14],
]
FEED_QUESTION = (
    "unread_rows",
    (1,),
    ["Leave out rows labelled BC12_Feed", "Read rows labelled BC12_Feed"],
)
SAMPLE_QUESTION = (
    "series",
    (1,),
    [
        "Sample = BC12_1",
        "Sample = BC12_2",
        "Sample = BC12_3",
        "Sample = BC12_4",
        "Read these labels as one series",
    ],
)
SIX_SAMPLES = (
    "series",
    (0,),
    [
        "Sample = S1",
        "Sample = S2",
        "Sample = S3",
        "Sample = S4",
        "Sample = S5",
        "Sample = S6",
        "Read these labels as one series",
    ],
)

HEAD = ["Sample", "Time (h)", "pH", "Temperature (C)", "Comment", "Note", "Remark"]
SIX = [[f"S{i + 1}", i, 7.1 + i / 10, 20.1 + i / 10] for i in range(6)]
SIX_ROLES = [TEXT, HOURS, value(1), value(1), NOTE, NOTE, NOTE]
TWO_TABLES = [
    ("table", (), ["Vessel 1 A1:G7, header in row 1", "Vessel 1 A8:G12, header in row 8"])
]
RUNS = [
    ["Sample", "Vessel", "Time (h)", "pH", "Comment", "Note"],
    ["S1", "Run1", 0, 7.1],
    ["S2", "Run1", 1, 7.2],
    ["Feed", "Run1", None, 8.3],
    ["S3", "Run1", 2, 7.4],
    ["S4", "Run2", 0, 7.5],
    ["S5", "Run2", 1, 7.6],
    [None, "Run2", None, 8.4, "probe", "manual"],
]
SERIES = ("series", (1,), ["Vessel = Run1", "Vessel = Run2", "No column names the series"])
FEED = ("unread_rows", (0,), ["Leave out rows labelled Feed", "Read rows labelled Feed"])


def _by_run(first: object, second: object) -> dict[str, object]:
    return {
        "1:Run1,unread": first,
        "1:Run1,read": UNREADABLE,
        "1:Run2,unread": second,
        "1:Run2,read": UNREADABLE,
        "none,unread": UNREADABLE,
        "none,read": UNREADABLE,
    }


def _at(day: int) -> datetime:
    return datetime(2024, 6, day, 10, tzinfo=UTC)


def _elapsed(ps: list[float]) -> list[list[object]]:
    return [
        ["Sample", "Vessel", "Time (h)", "pH", "Elapsed (h)", "Temperature (C)", "Note", "Remark"],
        ["S1", "Run1", 0, ps[0]],
        ["S2", "Run1", 1, ps[1], 1, 20.2],
        ["Feed", "Run1", None, None, None, 77.7],
        ["S3", "Run1", 2, ps[2], 2, 20.4],
        ["S4", "Run2", 0, ps[3], 0, 20.5],
        ["S5", "Run2", 1, ps[4], 1, 20.6],
        ["Review", "Run2", None, None, 2, None, "complete", "manual"],
        ["S6", "Run2", "offline", ps[5], 3, 20.8],
    ]


CASES = {
    "text in a value column of a feed row": (
        [HEAD, *SIX, ["Feed", None, "below detection", 26.2, "probe", "x"]],
        SIX_ROLES,
        [],
        {"": (6, 12, [])},
    ),
    "a date in a value column of a footer": (
        [HEAD, *SIX, ["Footer", None, date(2024, 6, 13), None, "printed", "archive"]],
        SIX_ROLES,
        [],
        {"": (6, 12, [])},
    ),
    "a number in a notes column": (
        [HEAD, *SIX, ["Total", None, None, None, 44.1, "archive", "ok"]],
        SIX_ROLES,
        [],
        {"": (7, 12, [])},
    ),
    "a second table": (
        [
            HEAD,
            *SIX,
            ["Specimen", "Time (h)", "Density", "Yield", "2", "Remark", "State"],
            *([f"U{i}", i, 30 + i, 50 + i] for i in range(4)),
        ],
        SIX_ROLES,
        TWO_TABLES,
        {"t1": ("clock_restart", "B9"), "t2": "layout_answer_invalid"},
    ),
    "a time of day in a value column stored as text": (
        [
            HEAD,
            *([f"S{i + 1}", i, f"{7.1 + i / 10:.1f}", 20.1 + i / 10] for i in range(6)),
            ["Footer", None, "12:30", None, "printed", "archive"],
            ["S7", 6, "7.7", 20.7],
        ],
        SIX_ROLES,
        [],
        {"": (7, 14, [])},
    ),
    "a second table with no times": (
        [
            HEAD,
            *SIX,
            ["Offline", None, 2.5, None, "Time (min)", "OD600", "Vessel"],
            *([None, None, 30 + i, None, 10 * i, 0.3 + i, "Batch-B"] for i in range(4)),
        ],
        SIX_ROLES,
        TWO_TABLES,
        {"t1": (6, 12, []), "t2": "layout_answer_invalid"},
    ),
    "a timed notes row": (
        [
            HEAD,
            *SIX,
            ["Review", 6, None, None, None, "complete", "manual"],
            ["S7", 7, "below detection", 20.7],
        ],
        SIX_ROLES,
        [],
        {"": (8, 13, [])},
    ),
    "a footer of totals": (
        [
            HEAD,
            *SIX,
            ["Total", None, 44.1, None, "all samples", "sum of pH"],
            ["Mean", None, 7.35, None, "all samples", "mean pH"],
            [None, None, None, None, "export complete"],
        ],
        SIX_ROLES,
        [],
        {"": (7, 12, [])},
    ),
    "a second timestamped table": (
        [
            ["Sample", "Timestamp", "pH", "Comment", "Note", "Remark", "Remarks"],
            *([f"S{i}", _at(i), 7.1 + i / 10] for i in range(1, 7)),
            ["Offline", _at(7), 2.5, "Note", "Remark", "Vessel", "Comments"],
            *([f"T{i}", _at(i), 20.1 + i / 10] for i in range(8, 12)),
        ],
        [TEXT, STAMP, value(1), NOTE, NOTE, NOTE, NOTE],
        TWO_TABLES,
        {"t1": (11, 11, []), "t2": "layout_answer_invalid"},
    ),
    "an unlabelled row past the table at the end": (
        [*RUNS, [None, "Run2"]],
        [TEXT, TEXT, HOURS, value(2), NOTE, NOTE],
        [SERIES, FEED],
        _by_run((3, 3, [4]), (3, 2, [4])),
    ),
    "an unlabelled row past the table before a timed row": (
        [*RUNS, ["S6", "Run2", 2, 7.7]],
        [TEXT, TEXT, HOURS, value(2), NOTE, NOTE],
        [SERIES, FEED],
        _by_run((3, 3, [4]), (3, 3, [4])),
    ),
    "a notes row past the table with one pH": (
        _elapsed([7.1] * 6),
        [TEXT, TEXT, HOURS, None, HOURS, value(4), NOTE, NOTE],
        [("identifier", (3,), ["Identifier", "Value"]), SERIES, FEED],
        {
            f"{ph},{key}": outcome
            for ph, read in (("identifier", (3, 2, [4])), ("value", (3, 5, [4])))
            for key, outcome in _by_run(read, (4, 3 if ph == "identifier" else 5, [4])).items()
        },
    ),
    "a notes row past the table with changing pH": (
        _elapsed([7.1, 7.2, 7.3, 7.4, 7.5, 7.6]),
        [TEXT, TEXT, HOURS, value(2), HOURS, value(4), NOTE, NOTE],
        [SERIES, FEED],
        _by_run((3, 5, [4]), (4, 5, [4])),
    ),
}


def _draft(data: bytes) -> Proposal:
    return propose_workbook(data, survey_workbook(data)).proposal


def _questions(proposal: Proposal) -> list[tuple[str, tuple[int, ...], list[str]]]:
    return [(q.kind, q.columns, [o.label for o in q.options]) for q in proposal.questions]


def _answers(proposal: Proposal, other: str) -> dict[str, str]:
    return {q.id: "unread" if q.kind == "unread_rows" else other for q in proposal.questions}


def _read_rows(result) -> list[int]:
    return sorted({record["row_index"] + 1 for record in result["raw_records"]})


def _outcome(data: bytes, proposal: Proposal, choice: tuple[str, ...]) -> object:
    try:
        answers = dict(zip((q.id for q in proposal.questions), choice, strict=True))
        layout = answer(proposal, answers)
    except LayoutRefusal as refused:
        return refused.code
    result = execute(data, layout, timezone="UTC")
    if not result["success"]:
        return result["error_code"], result["error_context"]["cell"].partition("!")[2]
    accounting = result["metadata"]["accounting"]
    return accounting["rows_read"], len(result["raw_records"]), accounting["unread_row_numbers"]


def test_a_feed_row_with_notes_past_the_drafted_table_is_asked_about_and_left_unread():
    data = one_sheet([FEED_HEADER, *FEED_ROWS])
    proposal = _draft(data)
    feed = proposal.questions[-1]

    result = execute(data, answer(proposal, _answers(proposal, "none")), timezone=None)

    assert _questions(proposal) == [SAMPLE_QUESTION, FEED_QUESTION]
    assert [(cell.row, cell.text) for cell in feed.evidence] == [(6, "BC12_Feed")]
    assert feed.options[0].sets == {"unread_rows": {"column": 1, "texts": ["BC12_Feed"]}}
    assert result["success"], result.get("error")
    assert result["metadata"]["accounting"]["unread_row_numbers"] == [6]
    assert _read_rows(result) == [2, 3, 4, 5, 7]


@pytest.mark.parametrize(("rows", "roles", "questions", "outcomes"), CASES.values(), ids=CASES)
def test_rows_past_the_table_that_no_label_leaves_out_draft_and_read_as_before(
    rows, roles, questions, outcomes
):
    data = one_sheet(rows)
    proposal = _draft(data)

    if "Vessel" not in rows[0]:
        questions = [*questions, SIX_SAMPLES]
        outcomes = {f"{key},none" if key else "none": result for key, result in outcomes.items()}
    choices = product(
        *(
            ["none"] if q.kind == "series" and q.columns == (0,) else [o.id for o in q.options]
            for q in proposal.questions
        )
    )
    results = {",".join(choice): _outcome(data, proposal, choice) for choice in choices}

    assert proposal.fields["header.find"] == rows[0]
    assert [proposal.fields.get(f"columns.{p}") for p in range(len(rows[0]))] == roles
    assert _questions(proposal) == questions
    assert results == outcomes


def test_feed_rows_in_and_past_the_table_are_left_out_by_one_label():
    rows = [*FEED_ROWS[:1], [None, "BC12_Feed", None, 400, 0], *FEED_ROWS[1:]]
    data = one_sheet([FEED_HEADER, *rows])
    proposal = _draft(data)

    result = execute(data, answer(proposal, _answers(proposal, "none")), timezone=None)

    assert _questions(proposal) == [SAMPLE_QUESTION, FEED_QUESTION]
    assert [cell.row for cell in proposal.questions[-1].evidence] == [3, 7]
    assert result["metadata"]["accounting"]["unread_row_numbers"] == [3, 7]
    assert _read_rows(result) == [2, 4, 5, 6, 8]


def test_a_label_a_later_timed_row_holds_is_not_offered_for_a_row_past_the_table():
    data = one_sheet([FEED_HEADER, *FEED_ROWS[:5], ["BC12", "BC12_Feed", 96, 15.1, 14]])
    proposal = _draft(data)

    result = execute(data, answer(proposal, _answers(proposal, "none")), timezone=None)

    assert proposal.questions[-1].options[0].sets == {
        "unread_rows": {"column": 5, "texts": ["fed 50 mL"]}
    }
    assert result["metadata"]["accounting"]["unread_row_numbers"] == [6]
    assert _read_rows(result) == [2, 3, 4, 5, 7]


def test_a_feed_row_past_the_table_with_a_cell_outside_its_columns_is_not_asked_about():
    feed = [*FEED_ROWS[4], "kept apart"]
    data = one_sheet([FEED_HEADER, *FEED_ROWS[:4], feed, FEED_ROWS[5]])
    proposal = _draft(data)

    result = execute(data, answer(proposal, _answers(proposal, "none")), timezone=None)

    assert _questions(proposal) == [SAMPLE_QUESTION]
    assert (result["error_code"], result["error_context"]["cell"]) == (
        "layout_cell_outside_table",
        "'Vessel 1'!H6",
    )


VESSELS = [
    ["Sample", "Vessel", "Time (h)", "pH", "Comment", "Note"],
    ["S1", "Run1", 0, 7.1],
    ["S2", "Run1", 1, 7.2],
    ["S3", "Run1", 2, 7.3],
    ["S4", "Run2", 0, 7.4],
    ["S5", "Run2", 1, 7.5],
    ["S6", "Run2", 2, 7.6],
]
VESSEL_FEED = ["Run2", None, 8.4, "fed 50 mL", "pump 2"]


def test_text_in_a_clock_cell_does_not_resume_readings_past_the_table():
    feed = ["Feed", "Run1", None, 8.4, "fed 50 mL", "pump 2"]
    data = one_sheet([*VESSELS, feed, ["S7", "Run2", "offline", 7.7]])
    proposal = _draft(data)

    assert _questions(proposal) == [SERIES]
    assert _outcome(data, proposal, ("1:Run2",)) == (3, 3, [])


@pytest.mark.parametrize(
    ("clock", "feed_run", "unread", "choices", "outcome"),
    [
        ("offline", "Run2", [], ("1:Run2",), (4, 4, [])),
        ("--", "Run2", [], ("1:Run2",), (4, 4, [])),
        (
            "n/a",
            "Run1",
            [
                (
                    "unread_rows",
                    (0,),
                    ["Leave out rows labelled Feed, S7", "Read rows labelled Feed, S7"],
                )
            ],
            ("1:Run2", "unread"),
            (4, 4, [8, 9]),
        ),
    ],
    ids=["offline", "dashes", "missing-marker"],
)
def test_leaving_out_rows_when_readings_resume_past_the_table(
    clock, feed_run, unread, choices, outcome
):
    feed = ["Feed", feed_run, None, 8.4, "fed 50 mL", "pump 2"]
    data = one_sheet([*VESSELS, feed, ["S7", "Run2", clock, 7.7], ["S8", "Run2", 3, 7.8]])
    proposal = _draft(data)

    assert _questions(proposal) == [SERIES, *unread]
    assert _outcome(data, proposal, choices) == outcome


@pytest.mark.parametrize(
    ("feed_run", "offline_run"),
    [("Run1", "Run2"), ("Run2", "Run1")],
    ids=["feed-in-run-1", "feed-in-run-2"],
)
def test_a_series_can_leave_out_its_feed_and_skip_an_unreadable_clock_in_another_run(
    feed_run, offline_run
):
    feed = ["Feed", feed_run, None, 8.4, "fed 50 mL", "pump 2"]
    data = one_sheet([*VESSELS, feed, ["S7", offline_run, "offline", 7.7], ["S8", "Run2", 3, 7.8]])
    proposal = _draft(data)

    assert _questions(proposal) == [SERIES, FEED]
    choices = product(*([o.id for o in q.options] for q in proposal.questions))
    assert {",".join(choice): _outcome(data, proposal, choice) for choice in choices} == _by_run(
        (3, 3, [8]), (4, 4, [8])
    )


@pytest.mark.parametrize(
    "rows",
    [
        [*VESSELS, [timedelta(hours=-1), *VESSEL_FEED]],
        [
            VESSELS[0],
            [timedelta(hours=1), *VESSELS[1][1:]],
            *VESSELS[2:],
            ["PT1H0M0S", *VESSEL_FEED],
        ],
    ],
    ids=["duration-label", "text-a-duration-stores"],
)
def test_a_label_is_the_text_the_executor_compares_in_every_row(rows):
    data = one_sheet([*rows, ["S7", "Run2", 3, 7.7]])
    proposal = _draft(data)
    choices = product(*([o.id for o in q.options] for q in proposal.questions))

    results = {",".join(choice): _outcome(data, proposal, choice) for choice in choices}

    assert proposal.questions[-1].options[0].sets == {
        "unread_rows": {"column": 4, "texts": ["fed 50 mL"]}
    }
    assert results == _by_run((3, 3, [8]), (4, 4, [8]))


def test_a_row_past_the_table_holding_a_timed_reading_is_not_asked_about():
    head = ["Sample", "Time (h)", "pH", "Elapsed (h)", "Temperature (C)", "Comment", "Note"]
    body = [[f"S{i}", i, 7 + i / 10, i, 20 + i / 10] for i in range(1, 7)]
    review = ["Review", None, 8.3, 7, 21.5, "pH during feed", "probe"]
    data = one_sheet(
        [head, *body, [None] * 5 + ["export note", "manual"], review, ["S8", 8, 7.8, 8]]
    )
    proposal = _draft(data)

    assert _questions(proposal) == [SIX_SAMPLES]
    result = execute(data, answer(proposal, {"q1": "none"}), timezone=None)
    assert len(result["raw_records"]) == 14
    (group,) = result["metadata"]["accounting"]["omissions"]
    assert [(r["cell"], r["text"]) for r in group["items"]] == [("'Vessel 1'!C9", "8.3")]


def test_a_row_past_the_table_whose_time_is_an_uncached_formula_is_not_asked_about():
    feed = [*FEED_ROWS[4][:2], Cell(formula="60"), *FEED_ROWS[4][3:]]
    data = one_sheet([FEED_HEADER, *FEED_ROWS[:4], feed, FEED_ROWS[5]])
    proposal = _draft(data)

    assert _questions(proposal) == [SAMPLE_QUESTION]
    result = execute(data, answer(proposal, {"q1": "none"}), timezone=None)
    (group,) = result["metadata"]["accounting"]["omissions"]
    assert group["code"] == "layout_formula_uncached"
    assert [(r["row"], r["time_text"], r["text"]) for r in group["items"]] == [(6, "=60", "400")]
    assert _read_rows(result) == [2, 3, 4, 5, 7]


def test_a_label_a_row_above_the_header_holds_is_not_offered_for_a_row_past_the_table():
    head = ["Sample", "Vessel", "Time (h)", "pH", "Comment", "Note"]
    body = [[f"S{i + 1}", f"Run{i // 3 + 1}", i % 3, 7.1 + i / 10] for i in range(6)]
    feed = ["Feed", "Run2", None, 8.4, "fed 50 mL", "pump 2"]
    rows = [[*head, "1:00:00"], ["Feed", "Run1", 0, 6.9], [*head, timedelta(hours=1)], *body]
    data = one_sheet([*rows, feed, ["S7", "Run2", 3, 7.7]])
    proposal = _draft(data)
    layout = answer(proposal, _answers(proposal, "1:Run1"))

    assert proposal.questions[-1].options[0].sets == {
        "unread_rows": {"column": 4, "texts": ["fed 50 mL"]}
    }
    assert _read_rows(execute(data, layout, timezone="UTC")) == [2, 4, 5, 6]


@pytest.mark.parametrize("clock", ["2", "3"])
def test_a_label_an_error_cell_holds_in_a_timed_row_is_not_offered_for_a_row_past_the_table(
    clock,
):
    head = ["Sample", "Vessel", "Time (h)", "Time (min)", "pH", "Comment", "Note"]
    body = [[f"S{i + 1}", f"Run{i // 3 + 1}", i % 3, i % 3 * 60, 7.1 + i / 10] for i in range(6)]
    body[0].append(Cell("#DIV/0!", error=True))
    feed = [None, "Run2", None, None, 8.4, "#DIV/0!", "manual"]
    data = one_sheet([head, *body, feed, ["S7", "Run2", 3, 180, 7.7]])
    proposal = _draft(data)
    chosen = {"time_column": clock, "series": "1:Run1", "unread_rows": "unread"}
    layout = answer(proposal, {q.id: chosen[q.kind] for q in proposal.questions})

    asked = next(q for q in proposal.questions if q.kind == "unread_rows")
    assert asked.options[0].sets == {"unread_rows": {"column": 6, "texts": ["manual"]}}
    assert _read_rows(execute(data, layout, timezone="UTC")) == [2, 3, 4]
