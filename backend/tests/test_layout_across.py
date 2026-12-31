from datetime import UTC, datetime

import pytest

from app.core.layout_profile import (
    LayoutRefusal,
    answer,
    execute,
    propose,
    propose_workbook,
    survey_workbook,
)
from tests.workbook_fixtures import Sheet, one_sheet, workbook


def _layout(data):
    draft = (
        propose_workbook(data, survey_workbook(data)).proposal
        if data.startswith(b"PK")
        else propose(data)
    )
    (question,) = draft.questions
    return answer(draft, {question.id: "across"})


@pytest.mark.parametrize(
    "data",
    [
        b"Notes\nTime (min),0,30,90\npH,7.3,7.2,6.8\nDO (%),89,71,63",
        one_sheet(
            [["Notes"], ["Time (min)", 0, 30, 90], ["pH", 7.3, 7.2, 6.8], ["DO (%)", 89, 71, 63]]
        ),
    ],
)
def test_across_preserves_channel_times_and_source_rows(data):
    result = execute(data, _layout(data), timezone=None)
    assert result["success"], result.get("error")
    assert [
        (r["column_name"], r["time_hours"], r["value_numeric"]) for r in result["raw_records"]
    ] == [
        ("pH", 0, 7.3),
        ("DO (%)", 0, 89),
        ("pH", 0.5, 7.2),
        ("DO (%)", 0.5, 71),
        ("pH", 1.5, 6.8),
        ("DO (%)", 1.5, 63),
    ]
    assert result["raw_records"][-1]["channel_descriptor"]["source_row"] == "4"
    assert result["metadata"]["preamble_sample"] == [{"row": 1, "column": 0, "text": "Notes"}]
    assert result["metadata"]["accounting"]["preamble_rows"] == 1


def test_time_across_wells_keeps_each_channel():
    data = one_sheet(
        [["Well #", "Time [h] ->", 0, 1], [1, "OD", 0.2, 0.4], [2, None, 0.5, 0.8]],
        merges=["B2:B3"],
    )
    result = execute(data, _layout(data), timezone=None)
    assert [(r["column_name"], r["value_numeric"]) for r in result["raw_records"]] == [
        ("Well 1 / OD", 0.2),
        ("Well 2 / OD", 0.5),
        ("Well 1 / OD", 0.4),
        ("Well 2 / OD", 0.8),
    ]


def test_transposed_invalid_reading_names_physical_cell():
    rows = [["Time (h)", 0, 1, 2], ["pH", 7, 6, 5]]
    layout = _layout(one_sheet(rows))
    rows[1][-1] = "bad"
    result = execute(one_sheet(rows), layout, timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, 7),
        (1, 6),
        (2, None),
    ]
    assert result["metadata"]["accounting"]["omissions"][0]["items"][0]["cell"] == "'Vessel 1'!D2"


def test_timestamp_across_columns():
    data = b"Timestamp,2025-06-01T00:00:00Z,2025-06-01T01:00:00Z\npH,7,6"
    result = execute(data, _layout(data), timezone="UTC")
    assert [r["ts_utc"] for r in result["raw_records"]] == [
        datetime(2025, 6, 1, tzinfo=UTC),
        datetime(2025, 6, 1, 1, tzinfo=UTC),
    ]


@pytest.mark.parametrize("xlsx", [False, True])
def test_a_second_time_row_cannot_hide_the_first_table(xlsx):
    rows = [["Time (h)", 0, 1], ["pH", 6, 7], ["Time (h)", 0, 1], ["DO", 40, 45]]
    data = one_sheet(rows) if xlsx else b"Time (h),0,1\npH,6,7\nTime (h),0,1\nDO,40,45"
    with pytest.raises(LayoutRefusal):
        propose_workbook(data, survey_workbook(data)) if xlsx else propose(data)


@pytest.mark.parametrize("xlsx", [False, True])
def test_numbered_channels_can_be_read_down_the_first_column(xlsx):
    rows = [["Time (h)", 1, 2, 3], [0, 6, 7, 8], [1, 3, 4, 5]]
    data = one_sheet(rows) if xlsx else b"Time (h),1,2,3\n0,6,7,8\n1,3,4,5"

    def draft(row=None):
        return (
            propose_workbook(data, survey_workbook(data), header_row=row).proposal
            if xlsx
            else propose(data, header_row=row)
        )

    option = draft().questions[0].option("down")
    layout = answer(draft(option.table.header_row), {})
    result = execute(data, layout, timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, 6),
        (0, 7),
        (0, 8),
        (1, 3),
        (1, 4),
        (1, 5),
    ]


@pytest.mark.parametrize("note", ["Timestamp,2024-05-01,12:30:00", "Zeit,08:00,16:00"])
def test_a_narrow_clock_note_above_a_wider_table(note):
    data = (note + "\nTime (h),pH,DO,OD\n0,7,40,1\n1,6,41,2").encode()
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 40, 1, 6, 41, 2]


def test_clock_restart_names_the_previous_cell():
    data = b"notes\nTime (h),1,3,4\npH,7,5,3"
    result = execute(data.replace(b"1,3,4", b"1,3,2"), _layout(data), timezone=None)
    assert "earlier than '3' in C2" in result["error"]


def test_a_short_turned_summary_does_not_take_priority_over_the_data():
    data = workbook(
        {
            "Summary": Sheet([["Time (h)", 0, 1], ["pH", 7, 6]]),
            "Data": Sheet([["Time (h)", "DO"], [0, 40], [1, 39], [2, 38], [3, 37]]),
        }
    )
    draft = propose_workbook(data, survey_workbook(data))
    assert draft.sheet == "Data"
    assert [q.kind for q in draft.proposal.questions] == ["table"]


@pytest.mark.parametrize(
    "data",
    [
        one_sheet([["Lot A", "Tube", "A1", "A2"], [None, "Age (h)", 0, 4], [None, "pH", 6, 7]]),
        b"Time (h),0,4\nSample,A1,A2\npH,6,7",
    ],
)
def test_time_across_preserves_tube_labels_by_column(data):
    result = execute(data, _layout(data), timezone=None)
    codes = result["metadata"]["accounting"]["sample_codes"]
    assert [(codes[str(r["row_index"])], r["value_numeric"]) for r in result["raw_records"]] == [
        ("A1", 6),
        ("A2", 7),
    ]


def test_sample_rows_on_both_sides_of_the_clock_are_ambiguous():
    data = b"Tube,A1,A2\nTime (h),0,4\nSample,S1,S2\npH,6,7"
    result = execute(data, _layout(data), timezone=None)
    assert "sample_codes" not in result["metadata"]["accounting"]
