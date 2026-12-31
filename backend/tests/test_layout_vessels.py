import json

import pytest

from app.core.layout_profile import (
    LayoutRefusal,
    answer,
    execute,
    list_series,
    parse_profile,
    propose,
    propose_workbook,
    select_series,
    survey_workbook,
)
from tests.workbook_fixtures import Sheet, one_sheet, workbook


@pytest.mark.parametrize(
    ("data", "second"),
    [
        (b"Time (h),V1 pH,V2 pH\n0,6,7\n1,6.2,7.3", "V2"),
        (b"Time (h),pH,Time (h),pH\n0,6,0,7\n1,6.2,1,7.3", "Column 3"),
        (
            one_sheet(
                [
                    ["Vessel A", None, "Vessel B", None],
                    ["Time (h)", "pH", "Time (h)", "pH"],
                    [0, 6, 0, 7],
                    [1, 6.2, 1, 7.3],
                ],
                merges=["A1:B1", "C1:D1"],
            ),
            "Vessel B",
        ),
    ],
)
def test_confirm_vessels_and_read_only_the_selected_columns(data, second):
    draft = (
        propose_workbook(data, survey_workbook(data)).proposal
        if data.startswith(b"PK")
        else propose(data)
    )
    (question,) = draft.questions
    layout = answer(draft, {question.id: "vessels"})
    assert list_series(data, layout.model_copy(update={"series": None}))[1] == (second, 2)
    result = execute(data, select_series(layout, second), timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, 7),
        (1, 7.3),
    ]


def _book(second="min", offset=0):
    return workbook(
        {
            "R1": Sheet([["Time", "pH"], ["min", ""], [0, 6], [60, 6.2]]),
            "R2": Sheet([["Time", "pH"], [second, ""], [0, 7], [60, 7.3], [120, 7.4]], top=offset),
        }
    )


def _sheets():
    data = _book()
    draft = propose_workbook(data, survey_workbook(data)).proposal
    profile = answer(draft, {}).model_dump(mode="json")
    profile["blocks"] = {"source": "sheets", "read": [{"marker": "R1"}, {"marker": "R2"}]}
    return parse_profile(json.dumps(profile))


@pytest.mark.parametrize("offset", [0, 3])
def test_list_and_read_matching_worksheets_by_name(offset):
    data = _book(offset=offset)
    layout = _sheets()
    assert list_series(data, layout) == [("R1", 2), ("R2", 3)]
    result = execute(data, select_series(layout, "R2"), timezone=None)
    assert result["metadata"]["accounting"]["sheet"] == "R2"
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, 7),
        (1, 7.3),
        (2, 7.4),
    ]


def test_a_different_units_row_blocks_assignment():
    with pytest.raises(LayoutRefusal) as caught:
        list_series(_book(second="h"), _sheets())
    assert caught.value.context["sheet"] == "R2"


def test_measurement_descriptions_do_not_name_vessels():
    data = b"Time (h),Reactor pH,Reactor temperature,Tank pressure,Vessel volume\n0,7,30,1,5\n1,6,31,2,4"
    assert not propose(data).questions


@pytest.mark.parametrize(("first", "second"), [("V1", "v1"), ("Vessel 1", "Vessel1")])
def test_alternate_spellings_share_the_first_label(first, second):
    data = f"Time (h),{first} pH,{second} DO,R2 pH\n0,7,50,6\n1,6,45,5".encode()
    draft = propose(data)
    layout = answer(draft, {draft.questions[0].id: "vessels"})
    assert list_series(data, layout.model_copy(update={"series": None})) == [(first, 2), ("R2", 2)]


def test_a_measurements_own_vessel_takes_priority_over_a_shared_clock():
    data = one_sheet(
        [["R1", None, "R2", None], ["Time (h)", "pH", "pH", "DO"], [0, 7, 6, 45], [1, 6, 5, 44]],
        merges=["A1:B1", "C1:D1"],
    )
    draft = propose_workbook(data, survey_workbook(data)).proposal
    layout = answer(draft, {draft.questions[0].id: "vessels"})
    result = execute(data, select_series(layout, "R2"), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [6, 45, 5, 44]


def test_unmerged_titles_do_not_assign_unlabeled_values_to_the_clocks_vessel():
    data = one_sheet(
        [
            ["R1", None, None, "R2", None],
            ["Time (h)", "pH", "DO", "OD", "CO2"],
            [0, 7, 44, 1, 2],
            [1, 6, 42, 3, 4],
        ]
    )
    draft = propose_workbook(data, survey_workbook(data)).proposal
    table, split, place = draft.questions
    assert place.columns == (1, 2, 4)
    layout = answer(
        draft,
        {table.id: "t1", split.id: "vessels", place.id: {1: "place0", 2: "place0", 4: "place1"}},
    )
    result = execute(data, select_series(layout, "R2"), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [1, 2, 3, 4]


def test_a_column_between_merged_groups_can_be_left_out():
    data = one_sheet(
        [
            ["R1", None, None, "R2", None],
            ["Time (h)", "pH", "Temp", "OD", "DO"],
            [0, 7, 30, 1, 2],
            [1, 6, 31, 3, 4],
        ],
        merges=["A1:B1", "D1:E1"],
    )
    draft = propose_workbook(data, survey_workbook(data)).proposal
    split, place = draft.questions
    assert place.columns == (2,)
    layout = answer(draft, {split.id: "vessels", place.id: "unplaced"})
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 6]
