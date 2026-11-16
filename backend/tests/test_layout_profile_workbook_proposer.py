"""The workbook proposer finds a workbook's tables, drafts one and asks when another is meant."""

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.proposal import Question, answer
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.workbook_proposer import WorkbookDraft, propose_workbook
from app.core.layout_profile.workbook_survey import survey_workbook
from tests.layout_profile_fixtures import readings
from tests.workbook_fixtures import Sheet, chart_tab, one_sheet, workbook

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

    result = execute(data, answer(draft.proposal, {}), timezone="UTC")

    assert (draft.proposal.fields["container.header_rows"], draft.proposal.questions) == (2, ())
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


def test_a_header_of_one_row_or_two_is_asked_and_either_can_be_drafted() -> None:
    draft = _draft(ONE_OR_TWO)
    question = draft.proposal.questions[0]
    one_row = _draft(ONE_OR_TWO, header_row=2)

    assert (question.kind, _tables(question)) == (
        "table",
        [("Vessel 1", 1, True), ("Vessel 1", 2, False)],
    )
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
