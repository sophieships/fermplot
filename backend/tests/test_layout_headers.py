import pytest

from app.core.layout_profile import (
    LayoutRefusal,
    answer,
    execute,
    propose,
    propose_workbook,
    survey_workbook,
)
from tests.workbook_fixtures import one_sheet


def _draft(data: bytes):
    return (
        propose_workbook(data, survey_workbook(data)).proposal
        if data.startswith(b"PK")
        else propose(data)
    )


@pytest.mark.parametrize(
    ("data", "choice"),
    [
        (b"0,7.2\n30,6.9\n90,6.5", "0:min"),
        (one_sheet([[7.2, 0], [6.9, 1800], [6.5, 5400]]), "1:s"),
        (b"7,2;0\n6,9;0,5\n6,5;1,5", "1:h"),
    ],
)
def test_headerless_choice_keeps_first_measurement(data, choice):
    draft = _draft(data)
    (question,) = draft.questions
    layout = answer(draft, {question.id: choice})
    result = execute(data, layout, timezone=None)
    assert result["success"], result.get("error")
    assert [
        (r["row_index"], r["time_hours"], r["value_numeric"]) for r in result["raw_records"]
    ] == [(0, 0, 7.2), (1, 0.5, 6.9), (2, 1.5, 6.5)]


@pytest.mark.parametrize(
    "data",
    [
        b"Instrument note\nTime,Glucose\nmin,g/L\n0,30\n60,23",
        one_sheet([["Operator note"], ["Time", "Glucose"], ["min", "g/L"], [0, 30], [60, 23]]),
        one_sheet(
            [
                ["Notes"],
                ["Time", "HPLC", None],
                [None, "Glucose", "Ethanol"],
                ["min", "g/L", "g/L"],
                [0, 30, 1],
                [60, 23, 2],
            ],
            merges=["A2:A3", "B2:C2"],
        ),
    ],
)
def test_units_and_notes_do_not_become_data(data):
    draft = _draft(data)
    result = execute(data, answer(draft, {}), timezone=None)
    assert result["success"], result.get("error")
    assert [
        (r["time_hours"], r["value_numeric"], r["unit_raw"])
        for r in result["raw_records"]
        if "Glucose" in r["column_name"]
    ] == [(0, 30, "g/L"), (1, 23, "g/L")]


def test_unnamed_text_requires_a_header():
    with pytest.raises(LayoutRefusal):
        propose(b"1,2\n3,not a reading\n")
