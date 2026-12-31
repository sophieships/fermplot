import pytest

from app.core.layout_profile import answer, execute, propose


@pytest.mark.parametrize(
    ("good", "bad", "uncertain", "missing"),
    [
        ("Good", "Bad", "Questionable", "-999"),
        ("192", "0", "64", "9999"),
        ("Good", "Bad", "Uncertain", "Bad Input"),
    ],
)
def test_bad_readings_do_not_remove_another_sensors_values(good, bad, uncertain, missing):
    data = (
        f"Time (h),DO (%),DO Quality,pH\n0,45,{good},7\n1,{missing},{bad},6\n2,43,{uncertain},5"
    ).encode()
    layout = answer(propose(data), {})
    result = execute(data, layout, timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, 45),
        (0, 7),
        (1, 6),
        (2, 43),
        (2, 5),
    ]
    assert result["raw_records"][3]["raw_metadata"] == {"questionable": True}
    assert not result["raw_records"][4]["raw_metadata"]
    assert result["metadata"]["accounting"]["source_marks"] == [
        {"column": 1, "reason": "bad", "count": 1, "rows": [3]},
        {"column": 1, "reason": "questionable", "count": 1, "rows": [4]},
    ]


@pytest.mark.parametrize("placeholder", ["-999", "9999", "-9999"])
def test_confirm_a_repeated_placeholder_once(placeholder):
    data = f"Time (h),DO (%)\n0,50\n1,{placeholder}\n2,{placeholder}\n3,48".encode()
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "omit"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [50, 48]
    assert result["metadata"]["accounting"]["source_marks"] == [
        {"column": 1, "reason": "placeholder", "count": 2, "rows": [3, 4]}
    ]
    kept = execute(data, answer(draft, {question.id: "keep"}), timezone=None)
    assert [r["value_raw"] for r in kept["raw_records"]] == ["50", placeholder, placeholder, "48"]


def test_a_disconnected_probe_can_be_left_out_even_once():
    data = b"Time (h),DO (%),Comment\n0,47,\n1,-9999,probe disconnected\n2,45,"
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "omit"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [47, 45]
