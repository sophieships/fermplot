"""Evidence that changes an editable import default into a required choice."""

import pytest

from app.core.layout_profile import answer, execute, propose, propose_workbook, survey_workbook
from tests.workbook_fixtures import one_sheet


@pytest.mark.parametrize(
    "rows",
    [
        "0,F1-0,0.1\n0,F2-0,5.1\n1,F1-1,0.2\n1,F2-1,5.2",
        "0,S1,0.1\n0,S2,5.1\n1,S3,0.2\n1,S4,5.2",
        "0,FlaskA-0,0.1\n5,FlaskB-0,5.1\n60,FlaskA-1,0.2\n65,FlaskB-1,5.2",
        "0,S1,0.1\n1,S2,0.2\n0,S3,5.1\n1,S4,5.2",
    ],
)
def test_unique_sample_names_do_not_settle_the_run(rows):
    draft = propose(f"Time (min),Sample,OD600\n{rows}".encode())
    assert [q.kind for q in draft.questions] == ["series"]


@pytest.mark.parametrize(
    ("data", "choice"),
    [
        (b"0,7.123\n1,7.456\n2,7.789", "0:h"),
        (b"Time (h),0,1,2\npH,7.123,7.456,7.789\nDO,8.123,8.456,8.789", "across"),
    ],
)
def test_decimal_default_can_be_changed_in_other_orientations(data, choice):
    draft = propose(data)
    (question,) = draft.questions
    (decimal,) = draft.defaults
    assert decimal.kind == "decimal"
    layout = answer(draft, {question.id: choice, decimal.id: "grouping"})
    assert execute(data, layout, timezone=None)["raw_records"][0]["value_numeric"] == 7123


def test_whole_numbers_in_the_same_column_leave_thousands_plausible():
    data = b"Time (h),Agitation\n0,300\n1,900\n2,1.200\n3,1.500"
    draft = propose(data)
    (question,) = draft.questions
    assert question.kind == "decimal"
    for choice, expected in [(".", 1.5), ("grouping", 1500)]:
        result = execute(data, answer(draft, {question.id: choice}), timezone=None)
        assert result["raw_records"][-1]["value_numeric"] == expected


def test_sparse_clock_must_agree_with_the_complete_clock():
    data = (
        b"Date,Sampled at,Glucose (g/L)\n2026-02-01 06:00:00,2026-02-01 01:00:00,3\n"
        b"2026-02-01 09:00:00,,4\n2026-02-01 12:00:00,2026-02-01 07:00:00,5"
    )
    assert [q.kind for q in propose(data).questions] == ["time_column"]
    same = data.replace(b" 01:", b" 06:").replace(b" 07:", b" 12:")
    assert answer(propose(same), {}).positions("time") == [0]


@pytest.mark.parametrize(
    ("heading", "first"),
    [
        ("Mode", "Seed"),
        ("Stage", "Seed N-1"),
        ("Phase", "Inoculum"),
        ("Step", "Preculture"),
        ("Stage", "N-1"),
        ("Stage", "Vorkultur"),
        ("Stage", "Inokulum"),
        ("Stage", "Seedtrain"),
        ("Stage", "Seed1"),
        ("Stage", "Preinoculum"),
        ("Stage", "Starter"),
    ],
)
def test_inoculum_to_production_can_be_separate_runs(heading, first):
    data = (
        f"Time (h),{heading},OD\n0,{first},1\n1,{first},2\n2,Production,3\n3,Production,4".encode()
    )
    assert [q.kind for q in propose(data).questions] == ["series"]


@pytest.mark.parametrize("second", [["OD600", "pH"], ["DO", "Temperature"]])
def test_group_headers_separating_measurements_require_review(second):
    data = one_sheet(
        [
            ["Run", "WT", "WT", "KO", "KO"],
            ["Time (h)", "OD600", "pH", *second],
            [0, 1, 2, 3, 4],
            [1, 2, 3, 4, 5],
        ]
    )
    draft = propose_workbook(data, survey_workbook(data)).proposal
    table = next(q for q in draft.questions if q.kind == "table")
    assert [o.table.header_row for o in table.options if o.table is not None] == [1, 2]


def test_switching_clock_preserves_the_selected_vessels():
    data = b"Time (h),Time (min),V1 pH,V2 pH\n0,0,6,8\n1,60,7,9"
    layout = answer(propose(data), {"vessels": "vessels", "clock": "1"})
    assert layout.labels() == {2: "V1", 3: "V2"}
    assert [r["value_numeric"] for r in execute(data, layout, timezone=None)["raw_records"]] == [
        6,
        7,
    ]


@pytest.mark.parametrize("heading", ["OD dilution", "OD factor", "OD path length (cm)"])
def test_constant_scale_needs_a_choice_and_follows_the_selected_clock(heading):
    data = f"Time (h),Time (min),{heading},pH\n0,0,10,6\n1,60,10,7".encode()
    draft = propose(data)
    (question,) = draft.questions
    assert question.kind == "identifier"
    layout = answer(draft, {question.id: {2: "value"}, "clock": "1"})
    result = execute(data, layout, timezone=None)
    assert [(r["time_column_position"], r["value_numeric"]) for r in result["raw_records"]] == [
        (1, 10),
        (1, 6),
        (1, 10),
        (1, 7),
    ]


@pytest.mark.parametrize("heading", ["Kultivierungszeit", "Samplingtime", "Prøvetid"])
def test_compound_time_name_with_a_units_row(heading):
    data = f"{heading};pH;OD\nh;-;-\n0;6;5\n1;7;6".encode()
    layout = answer(propose(data), {})
    assert execute(data, layout, timezone=None)["raw_records"][-1]["time_hours"] == 1
