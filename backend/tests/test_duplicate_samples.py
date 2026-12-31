import pytest

from app.core.layout_profile import LayoutRefusal, answer, execute, propose, read_samples
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, profile

HEADER = b"Time (h),Sample ID,Glucose (g/L),Acetate (g/L)\n"
BODY = b"0,V01-S01,21.143,0\n1,V01-S02,21.099,0.005\n"
DRAW = b"1.95,V01-S03,20.857,0.033\n"


def test_sugar_panel_keeps_the_first_copy_and_reports_the_second_in_both_readers():
    data = HEADER + BODY + DRAW + DRAW
    layout = answer(propose(data), {})
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [
        21.143,
        0,
        21.099,
        0.005,
        20.857,
        0.033,
    ]
    (group,) = result["metadata"]["accounting"]["omissions"]
    assert (group["count"], group["items"][0]["row"], group["items"][0]["note"]) == (
        1,
        5,
        "same as row 4",
    )
    samples = profile(
        ["Time (h)", "Sample ID", "Glucose (g/L)", "Acetate (g/L)"],
        [HOURS, SAMPLE_CODE, analyte("glucose"), analyte("acetate_conc")],
        target="samples",
    )
    read = read_samples(data, samples, timezone=None)
    assert [r.row_number for r in read.rows] == [2, 2, 3, 3, 4, 4]
    assert read.omissions == [group]


def test_a_conflicting_sample_requires_one_real_row_and_the_choice_cannot_follow_a_new_value():
    data = HEADER + BODY + DRAW + DRAW.replace(b"0.033", b"0.034")
    draft = propose(data)
    (q,) = draft.questions
    assert [o.label for o in q.options] == [
        "Row 4 · Acetate (g/L) 0.033",
        "Row 5 · Acetate (g/L) 0.034",
    ]
    with pytest.raises(LayoutRefusal, match="not answered"):
        answer(draft, {})
    resolved = answer(draft, {q.id: "5"})
    result = execute(data, resolved, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]][-2:] == [20.857, 0.034]
    (group,) = result["metadata"]["accounting"]["omissions"]
    assert (group["items"][0]["row"], group["items"][0]["note"]) == (4, "chose row 5")
    stale = execute(data.replace(b"0.034", b"0.042"), resolved, timezone=None)
    assert stale["error_context"]["rows"] == [4, 5]


@pytest.mark.parametrize(
    "rows",
    [
        b"0,S1,3\n0,S2,4\n1,S3,4\n",
        b"0,S1,3\n1,S1,3\n2,S2,4\n",
        b"0,,3\n0,,4\n1,,5\n",
    ],
)
def test_distinct_samples_or_clocks_are_not_duplicates(rows):
    data = b"Time (h),Sample ID,pH\n" + rows
    layout = profile(
        ["Time (h)", "Sample ID", "pH"],
        [HOURS, {"role": "unread", "reason": "text"}, {"role": "value", "time_column": 0}],
    )
    assert [r["row_index"] for r in execute(data, layout, timezone=None)["raw_records"]] == [
        1,
        2,
        3,
    ]


def test_labeled_replicates_at_the_same_time_keep_their_individual_results():
    layout = profile(
        ["Time (h)", "Sample ID", "Replicate", "Glucose (g/L)"],
        [HOURS, SAMPLE_CODE, {"role": "repeat"}, analyte("glucose")],
        target="samples",
    )
    data = b"Time (h),Sample ID,Replicate,Glucose (g/L)\n0,S1,1,1.2\n0,S1,2,1.4\n"
    read = read_samples(data, layout, timezone=None)
    assert [(r.repeat_ordinal, r.value) for r in read.rows] == [(1, 1.2), (2, 1.4)]
