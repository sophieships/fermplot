from app.core.layout_profile.executor import execute
from app.core.layout_profile.proposer import propose
from tests.layout_profile_fixtures import HOURS, profile, value


def test_partial_layout_keeps_siblings_and_groups_original_text():
    data = b"Time (h),pH,DO\n0,7,28\n1, note ,30\n,8,33\n2,6,32\n"
    draft = propose(data)
    assert draft.fields["columns.1"]["role"] == "value"
    layout = profile(["Time (h)", "pH", "DO"], [HOURS, value(), value()])
    result = execute(data, layout, timezone=None)
    assert [(r["row_index"], r["value_numeric"]) for r in result["raw_records"]] == [
        (1, 7),
        (1, 28),
        (2, 30),
        (4, 6),
        (4, 32),
    ]
    accounting = result["metadata"]["accounting"]
    assert (accounting["rows_read"], accounting["rows_lost"]) == (3, 1)
    comment, missing = accounting["omissions"]
    assert comment["items"] == [
        {"row": 3, "cell": "R3C2", "channel": "pH", "text": " note ", "time_text": "1"}
    ]
    assert (missing["code"], missing["count"]) == ("time_missing", 2)
    assert [item["text"] for item in missing["items"]] == ["8", "33"]


def test_most_rows_unreadable_refuses_even_with_many_blank_lines():
    layout = profile(["Time (h)", "pH"], [HOURS, value()])
    result = execute(b"Time (h),pH\n0,7\n,8\n\n\n\n2,error\n", layout, timezone=None)
    assert result["raw_records"] == []
    assert result["error_context"]["rows_lost"] == 2
