import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.proposal import answer
from app.core.layout_profile.proposer import propose
from tests.layout_profile_fixtures import HOURS, profile, value
from tests.workbook_fixtures import PERCENT, Cell, one_sheet, read_ok, sheet_profile


@pytest.mark.parametrize("token", ["1,234.5", "1.234,5", "1 234,5", "1\u202f234,5", "1'234.5"])
def test_grouping_and_decimal_are_inferred_together(token):
    data = f"Time (h);RPM\n0;{token}\n1;1300\n2;1350\n".encode()
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [1234.5, 1300, 1350]


def test_ambiguous_grouping_has_two_executable_answers():
    data = b"Time (h);RPM\n0;1,234\n1;1,235\n"
    draft = propose(data)
    (question,) = draft.questions
    results = []
    for choice in (",", "grouping"):
        layout = answer(draft, {question.id: choice})
        results.append(execute(data, layout, timezone=None)["raw_records"][0]["value_numeric"])
    assert results == [1.234, 1234]


def test_excel_percent_and_written_points_share_a_percent_axis():
    header = ["Time (h)", "DO (%)"]
    data = one_sheet([header, [0, Cell(0.29, PERCENT)], [1, 35], [2, "40%"]])
    result = read_ok(data, sheet_profile(header, [HOURS, value()]))
    assert [(r["value_numeric"], r["unit_raw"]) for r in result["raw_records"]] == [
        (29, "%"),
        (35, "%"),
        (40, "%"),
    ]


def test_nondetects_are_unavailable_and_limits_keep_their_direction():
    data = b"Time (h),Glucose\n0,1\n1,<0.05\n2,n.d.\n3,>5\n4,2\n"
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [1, None, None, None, 2]
    assert [
        (group["code"], group["items"][0]["text"])
        for group in result["metadata"]["accounting"]["omissions"]
    ] == [("below_detection", "<0.05"), ("not_detected", "n.d."), ("above_detection", ">5")]


def test_wrong_group_width_and_conflicting_percent_are_reported():
    layout = profile(["Time (h)", "Glucose (g/L)"], [HOURS, value()], delimiter="semicolon")
    data = b"Time (h);Glucose (g/L)\n0;2\n1;2,34.5\n2;12%\n3;3\n4;2\n"
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [2, 3, 2]
    assert [g["items"][0]["text"] for g in result["metadata"]["accounting"]["omissions"]] == [
        "2,34.5",
        "12%",
    ]


def test_an_unlabeled_percent_and_plain_number_need_a_unit():
    header = ["Time (h)", "DO"]
    data = one_sheet([header, [0, Cell(0.29, PERCENT)], [1, 0.35]])
    result = execute(data, sheet_profile(header, [HOURS, value()]), timezone=None)
    assert result["error_context"]["cell"] == "'Vessel 1'!B3"
    assert result["raw_records"] == []
