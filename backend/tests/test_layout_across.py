from datetime import UTC, datetime

import pytest

from app.core.layout_profile import answer, execute, propose, propose_workbook, survey_workbook
from tests.workbook_fixtures import one_sheet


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
    assert result["error_context"]["cell"] == "'Vessel 1'!D2"


def test_timestamp_across_columns():
    data = b"Timestamp,2025-06-01T00:00:00Z,2025-06-01T01:00:00Z\npH,7,6"
    result = execute(data, _layout(data), timezone="UTC")
    assert [r["ts_utc"] for r in result["raw_records"]] == [
        datetime(2025, 6, 1, tzinfo=UTC),
        datetime(2025, 6, 1, 1, tzinfo=UTC),
    ]
