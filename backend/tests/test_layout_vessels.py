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


@pytest.mark.parametrize(
    ("header", "a", "b"),
    [("Flask", "F1", "F2"), ("Well", "A1", "A2"), ("Batch ID", "1", "2"), ("Vessel", "R3", "R4")],
)
def test_one_reading_per_vessel_still_requires_assignment(header, a, b):
    data = f"Time (h),{header},pH\n0,{a},7.2\n1,{b},6.9".encode()
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: f"1:{b}"}), timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [(1, 6.9)]


def test_handwritten_flask_groups_require_confirmation():
    data = one_sheet([["Time (h)", "Flask A", "Flask B"], [0, 6, 7], [1, 6.2, 7.3]])
    draft = propose_workbook(data, survey_workbook(data)).proposal
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "vessels"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [6, 6.2]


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


@pytest.mark.parametrize(
    "header",
    [
        "V1 (%),V2 (%)",
        "Tank 1 level (kg),Tank 2 level (kg)",
        "R1 weight,R2 weight",
        "R1 valve,R2 pump",
    ],
)
def test_equipment_readings_do_not_define_vessels(header):
    data = f"Time (h),{header}\n0,5,7\n1,6,8".encode()
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [5, 7, 6, 8]


def test_well_addresses_are_named_vessels():
    data = b"Time (h),A1,A2,B1\n0,5,7,9\n1,6,8,10"
    draft = propose(data)
    layout = answer(draft, {draft.questions[0].id: "vessels"})
    assert list_series(data, layout.model_copy(update={"series": None})) == [
        ("A1", 2),
        ("A2", 2),
        ("B1", 2),
    ]


def test_vessels_and_a_shared_room_temperature():
    data = b"Time (h),R1 pH,R2 pH,Room temp (C)\n0,7,6,24\n1,8,5,25"
    draft = propose(data)
    split, place = draft.questions
    assert place.columns == (3,)
    layout = answer(draft, {split.id: "vessels", place.id: "unplaced"})
    result = execute(data, select_series(layout, "R2"), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [6, 5]
    combined = execute(data, answer(draft, {split.id: "one"}), timezone=None)
    assert len(combined["raw_records"]) == 6


def test_select_a_clock_and_vessels_together():
    data = (
        b"Timestamp,Time (h),R1 DO (%),R2 DO (%)\n"
        b"2024-05-01T00:00:00Z,0,40,50\n2024-05-01T01:00:00Z,1,41,49"
    )
    draft = propose(data)
    clock, split = draft.questions
    layout = answer(draft, {clock.id: "1", split.id: "vessels"})
    result = execute(data, select_series(layout, "R2"), timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, 50),
        (1, 49),
    ]


def test_rejected_rows_and_vessels_are_independent():
    data = b"Time (h),R1 pH,R2 pH,Status\n0,7,6,accepted\n1,5,4,rejected\n2,6,8,accepted"
    draft = propose(data)
    rejected, split = draft.questions
    layout = answer(draft, {rejected.id: "reject", split.id: "vessels"})
    result = execute(data, select_series(layout, "R2"), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [6, 8]
