"""The workbook proposer finds a workbook's tables, drafts one and asks when another is meant."""

from dataclasses import replace

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import MAX_COLUMNS
from app.core.layout_profile.proposal import Question, answer
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.workbook_proposer import WorkbookDraft, propose_workbook
from app.core.layout_profile.workbook_survey import SheetSurvey, survey_workbook
from app.core.layout_profile.xlsx_bounds import LIMITS
from tests.layout_profile_fixtures import readings
from tests.workbook_fixtures import Sheet, chart_tab, one_sheet, part, with_part, workbook

VESSEL = ["Time (h)", "Temp (°C)", "pH"]
ROWS = [[hour, round(36.5 + hour / 20, 2), round(7.2 - hour / 100, 2)] for hour in range(40)]
OFFLINE = [["Time (h)", "OD600"], *([hour * 8, round(0.2 * hour + 0.1, 2)] for hour in range(5))]
TWO_TABLES = one_sheet([*OFFLINE, [], VESSEL, *ROWS])
ONE_OR_TWO = one_sheet(
    [
        ["Time (h)", "Reactor", None, None],
        [None, "Temp (°C)", "pH", "DO (%)"],
        *([hour, 37 + hour / 100, 7 - hour / 100, 40 + hour] for hour in range(30)),
    ]
)
RUNS = workbook({f"Vessel {n}": Sheet([VESSEL, *ROWS]) for n in (1, 2, 3)})


def _draft(data: bytes, **choice: object) -> WorkbookDraft:
    return propose_workbook(data, survey_workbook(data), **choice)


def _tables(question: Question) -> list[tuple[str, int, bool]]:
    return [(o.table.sheet, o.table.header_row, bool(o.sets)) for o in question.options if o.table]


def _refusal(data: bytes, **choice: object) -> LayoutRefusal:
    with pytest.raises(LayoutRefusal) as raised:
        _draft(data, **choice)
    return raised.value


def test_a_title_block_above_the_header_is_passed_over_and_the_table_reads() -> None:
    data = one_sheet([["Bioreactor export"], ["Operator", "A. N."], [], VESSEL, *ROWS])
    draft = _draft(data)

    result = execute(data, answer(draft.proposal, {}), timezone="UTC")

    assert draft.proposal.questions == ()
    assert draft.proposal.fields["header.find"] == VESSEL
    assert readings(result)[:2] == [
        (4, "Temp (°C)", "°C", 0.0, None, 36.5),
        (4, "pH", None, 0.0, None, 7.2),
    ]


def test_a_merged_two_row_header_joins_each_group_to_its_names() -> None:
    data = one_sheet(
        [
            ["Time (h)", "Temp (°C)", None, "pH", None],
            [None, "R1", "R2", "R1", "R2"],
            *(
                [hour, 37 + hour / 100, 37.1 + hour / 100, 7 - hour / 100, 7.1 - hour / 200]
                for hour in range(30)
            ),
        ],
        merges=["A1:A2", "B1:C1", "D1:E1"],
    )
    draft = _draft(data)

    (question,) = draft.proposal.questions
    result = execute(data, answer(draft.proposal, {question.id: "one"}), timezone="UTC")

    assert draft.proposal.fields["header.find"] == [
        "Time (h)",
        "Temp (°C) / R1",
        "Temp (°C) / R2",
        "pH / R1",
        "pH / R2",
    ]
    assert readings(result)[:2] == [
        (2, "Temp (°C) / R1", "°C", 0.0, None, 37.0),
        (2, "Temp (°C) / R2", "°C", 0.0, None, 37.1),
    ]


def test_readings_beside_the_header_widen_the_table_to_their_column() -> None:
    data = one_sheet([VESSEL, *ROWS[:20], *([*row, row[0] * 60] for row in ROWS[20:])])
    draft = _draft(data)

    result = execute(data, answer(draft.proposal, {}), timezone="UTC")

    assert draft.proposal.fields["header.find"] == [*VESSEL, ""]
    assert (result["success"], len(readings(result))) == (True, 80)


def test_sheets_of_one_layout_form_a_group_and_draft_with_no_question() -> None:
    survey = survey_workbook(RUNS)
    first = propose_workbook(RUNS, survey)
    second = propose_workbook(RUNS, survey, sheet="Vessel 2")

    assert survey.groups() == [["Vessel 1", "Vessel 2", "Vessel 3"]]
    assert (first.proposal.fields["container.sheet"], first.proposal.questions) == ("Vessel 1", ())
    assert (second.proposal.fields["container.sheet"], second.proposal.questions) == (
        "Vessel 2",
        (),
    )


def test_a_readme_and_a_sheet_of_notes_are_unlikely_and_passed_over() -> None:
    data = workbook(
        {
            "Read me": Sheet([["About this export"], ["Columns are hourly readings"]]),
            "Sheet2": Sheet([["Operator", "A. N."], ["Site", "Lab 3"], ["Medium", "YPD"]]),
            "Data": Sheet([VESSEL, *ROWS]),
        }
    )
    survey = survey_workbook(data)

    assert [(s.name, s.unlikely) for s in survey.sheets] == [
        ("Read me", "name"),
        ("Sheet2", "text"),
        ("Data", None),
    ]
    assert propose_workbook(data, survey).proposal.fields["container.sheet"] == "Data"


def test_two_tables_on_a_sheet_ask_which_is_meant_before_anything_else() -> None:
    draft = _draft(TWO_TABLES)
    question = draft.proposal.questions[0]

    profile = answer(draft.proposal, {question.id: "t1"})
    with pytest.raises(LayoutRefusal) as other:
        answer(draft.proposal, {question.id: "t2"})

    assert (question.id, question.kind) == ("q1", "table")
    assert _tables(question) == [("Vessel 1", 8, True), ("Vessel 1", 1, False)]
    assert profile.header.find == tuple(VESSEL)
    assert (other.value.code, other.value.context["header_row"]) == ("layout_answer_invalid", 1)


def test_a_header_row_drafts_from_the_table_it_names_and_asks_no_table() -> None:
    draft = _draft(TWO_TABLES, header_row=1)

    assert draft.proposal.fields["header.find"] == ["Time (h)", "OD600"]
    assert [q.kind for q in draft.proposal.questions] == []


def test_the_header_with_the_only_clock_is_selected_and_can_be_changed() -> None:
    draft = _draft(ONE_OR_TWO)
    one_row = _draft(ONE_OR_TWO, header_row=2)

    result = execute(ONE_OR_TWO, answer(draft.proposal, {}), timezone=None)
    assert len(result["raw_records"]) == 90
    assert draft.proposal.fields["container.header_rows"] == 2
    assert one_row.proposal.fields["container.header_rows"] == 1
    assert one_row.proposal.fields["header.find"] == ["", "Temp (°C)", "pH", "DO (%)"]


@pytest.mark.parametrize("header_row", [7, 49], ids=["blank", "past"])
def test_a_header_row_that_is_blank_or_past_the_sheet_is_refused(header_row: int) -> None:
    refusal = _refusal(TWO_TABLES, header_row=header_row)

    assert (refusal.code, refusal.context) == (
        "layout_header_row_out_of_range",
        {"header_row": header_row, "rows": 48, "sheet": "Vessel 1"},
    )


def test_a_sheet_the_workbook_lacks_or_a_chart_tab_is_not_drafted() -> None:
    charted = chart_tab(RUNS, 2)

    missing = _refusal(RUNS, sheet="Vessel 9")
    chart = _refusal(charted, sheet="Vessel 2")

    assert (missing.code, missing.context["sheets"]) == (
        "layout_sheet_not_found",
        ["Vessel 1", "Vessel 2", "Vessel 3"],
    )
    assert (chart.code, chart.context) == (
        "layout_sheet_not_found",
        {"sheet": "Vessel 2", "kind": "chart"},
    )
    assert [s.kind for s in survey_workbook(charted).sheets] == ["worksheet", "chart", "worksheet"]


def test_typed_numbers_beside_text_numbers_never_decide_the_decimal_separator() -> None:
    rows = [[hour, 36.5 + hour / 20, f"7,{10 + hour}"] for hour in range(12)]

    proposal = _draft(one_sheet([VESSEL, *rows])).proposal

    assert proposal.fields["number.decimal"] == ","
    assert {cell.column for cell in proposal.evidence["number.decimal"]} == {2}


def _outcome(sheet: SheetSurvey) -> tuple[SheetSurvey, object]:
    refusal = sheet.refusal and (sheet.refusal.code, sheet.refusal.context)
    return replace(sheet, refusal=None), refusal


def test_each_sheet_of_a_survey_reads_as_it_would_alone() -> None:
    sheets = {
        "Vessel 1": Sheet([VESSEL, *ROWS]),
        "Offline": Sheet(OFFLINE, top=2),
        "Wide": Sheet([["x"]], left=MAX_COLUMNS),
        "Sheet4": Sheet([["Operator", "A. N."], ["Site", "Lab 3"]]),
        "Vessel 2": Sheet([VESSEL, *ROWS[:8]], left=1),
    }

    survey = survey_workbook(workbook(sheets))
    alone = [survey_workbook(workbook({name: sheet})).sheets[0] for name, sheet in sheets.items()]

    assert [_outcome(s) for s in survey.sheets] == [_outcome(s) for s in alone]
    assert [s.unlikely for s in survey.sheets] == [None, None, "unreadable", "text", None]


def _padded(data: bytes, member: str, spaces: int) -> bytes:
    content = part(data, member).replace(b"</worksheet>", b" " * spaces + b"</worksheet>")
    return with_part(data, member, content)


def test_sheets_past_the_bytes_a_survey_reads_are_unread_unless_named_first() -> None:
    data = RUNS
    for member in ("xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml"):
        data = _padded(data, member, LIMITS["read_bytes"] // 2)

    survey = survey_workbook(data)
    named = survey_workbook(data, "Vessel 3")

    assert [(s.name, s.refusal and s.refusal.context["bound"]) for s in survey.sheets] == [
        ("Vessel 1", None),
        ("Vessel 2", "read_bytes"),
        ("Vessel 3", "read_bytes"),
    ]
    assert [s.refusal and s.refusal.context["bound"] for s in named.sheets] == [
        None,
        "read_bytes",
        None,
    ]
    draft = propose_workbook(data, named, sheet="Vessel 3")
    assert draft.proposal.fields["container.sheet"] == "Vessel 3"
    second, third = (s.refusal for s in survey.sheets[1:])
    assert second and third and third.context["found"] == second.context["found"]
    assert (second.__traceback__, third.__traceback__) == (None, None)


def test_sheets_past_the_cells_a_survey_walks_are_unread_unless_named_first(monkeypatch) -> None:
    area = (len(ROWS) + 1) * len(VESSEL)
    monkeypatch.setitem(LIMITS, "survey_cells", 2 * area)

    survey = survey_workbook(RUNS)
    named = survey_workbook(RUNS, "Vessel 3")

    assert [s.refusal and s.refusal.context["bound"] for s in survey.sheets] == [
        None,
        None,
        "survey_cells",
    ]
    assert [s.refusal and s.refusal.context["bound"] for s in named.sheets] == [
        None,
        "survey_cells",
        None,
    ]


def test_one_reading_table_between_setup_and_summary_is_selected_and_bounded():
    data = one_sheet(
        [
            ["Setup"],
            ["Parameter", "Setting"],
            ["Speed", 200],
            ["Volume", 5],
            [],
            ["Time (h)", "pH"],
            [0, 7],
            [1, 6],
            [],
            ["Summary"],
            ["Metric", "Mean"],
            ["pH", 6.5],
            ["Count", 2],
        ]
    )
    draft = _draft(data)
    result = execute(data, answer(draft.proposal, {}), timezone=None)
    assert [(r["row_index"], r["value_numeric"]) for r in result["raw_records"]] == [(6, 7), (7, 6)]
    assert [
        (t.title, t.header_row, t.last_row) for t in survey_workbook(data).sheets[0].candidates
    ] == [("Setup", 1, 3), (None, 5, 7), ("Summary", 10, 12)]


def test_a_text_legend_has_its_own_range_outside_the_readings():
    data = one_sheet(
        [
            ["Time (h)", "pH"],
            [0, 7],
            [1, 6],
            [],
            ["Legend"],
            ["Code", "Meaning"],
            ["A", "Initial"],
            ["B", "End"],
        ]
    )
    draft = _draft(data)
    result = execute(data, answer(draft.proposal, {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 6]
    legend = survey_workbook(data).sheets[0].candidates[-1]
    assert (legend.title, legend.header_row, legend.last_row) == ("Legend", 5, 7)
