import pytest

from app.core.layout_profile import (
    LayoutRefusal,
    answer,
    execute,
    list_series,
    propose,
    propose_workbook,
    select_series,
    survey_workbook,
)
from tests.workbook_fixtures import one_sheet


def _tables(xlsx, titles=()):
    rows = []
    for index in range(2):
        if titles:
            rows.append([titles[index]])
        start = 0 if titles else index * 2
        rows.extend([["Time (h)", "pH"], [start, 6.2 + index], [start + 1, 6.3 + index]])
    if xlsx:
        return one_sheet(rows)
    return "\n".join(",".join(map(str, row)) for row in rows).encode()


def _draft(data, xlsx):
    return propose_workbook(data, survey_workbook(data)).proposal if xlsx else propose(data)


@pytest.mark.parametrize("xlsx", [False, True])
def test_confirm_one_run_preserves_source_rows(xlsx):
    data = _tables(xlsx)
    draft = _draft(data, xlsx)
    (question,) = draft.questions
    layout = answer(draft, {question.id: "join"})
    result = execute(data, layout, timezone=None)
    assert result["success"], result.get("error")
    assert [
        (r["row_index"], r["time_hours"], r["value_numeric"]) for r in result["raw_records"]
    ] == [(1, 0, 6.2), (2, 1, 6.3), (4, 2, 7.2), (5, 3, 7.3)]
    assert result["metadata"]["accounting"]["unread_row_numbers"] == [4]


@pytest.mark.parametrize("xlsx", [False, True])
@pytest.mark.parametrize(
    "titles", [("Vessel A", "Vessel B"), ("Day 1", "Day 2"), ("Sample a", "Sample b")]
)
def test_named_tables_split_into_series_and_validate_titles_on_reuse(xlsx, titles):
    data = _tables(xlsx, titles)
    draft = _draft(data, xlsx)
    (question,) = draft.questions
    layout = answer(draft, {question.id: "separate"})
    assert list_series(data, layout.model_copy(update={"series": None})) == [
        (titles[0], 2),
        (titles[1], 2),
    ]
    result = execute(data, select_series(layout, titles[1]), timezone=None)
    assert result["success"], result.get("error")
    assert [(r["row_index"], r["value_numeric"]) for r in result["raw_records"]] == [
        (6, 7.2),
        (7, 7.3),
    ]
    changed = _tables(xlsx, (titles[0], "Another"))
    assert execute(changed, layout, timezone=None)["error_context"]["row"] == 6


@pytest.mark.parametrize("xlsx", [False, True])
def test_ambiguous_duplicate_titles_require_distinct_names(xlsx):
    with pytest.raises(LayoutRefusal) as caught:
        _draft(_tables(xlsx, ("Vessel A", "Vessel A")), xlsx)
    assert caught.value.context["rows"] == [1, 5]


@pytest.mark.parametrize("separator", [",,", ",Calibration,"])
def test_repeated_separators_are_not_headers(separator):
    data = f"Time (h),pH,Event\n0,7,\n1,6,\n{separator}\n2,5,\n{separator}\n3,4,\n"
    draft = propose(data.encode())
    assert draft.fields["header.find"] == ["Time (h)", "pH", "Event"]


@pytest.mark.parametrize("xlsx", [False, True])
def test_different_first_header_cannot_be_dropped(xlsx):
    rows = [["pH", "Time (h)"], [7, 0], [6, 1]] + [["Time (h)", "pH"], [0, 5], [1, 4]] * 2
    data = one_sheet(rows) if xlsx else "\n".join(",".join(map(str, row)) for row in rows).encode()
    with pytest.raises(LayoutRefusal) as caught:
        _draft(data, xlsx)
    assert caught.value.context["rows"] == [1, 4]


def test_equivalent_titles_require_distinct_names():
    with pytest.raises(LayoutRefusal) as caught:
        propose(_tables(False, ("Vessel #1", "vessel1")))
    assert caught.value.context["rows"] == [1, 5]


@pytest.mark.parametrize("event", ["Feed rate updated", "Time out"])
def test_repeated_notes_do_not_replace_the_header(event):
    data = (
        "Time (h),pH,Operator,Note\n0,7,,\n1,6,,\n2,5,,\n3,4,,\n"
        f",,AK,{event}\n4,3,,\n,,AK,{event}\n5,2,,"
    ).encode()
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "unread"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 6, 5, 4, 3, 2]


def test_volume_below_start_time_metadata_is_not_an_earlier_table():
    data = (
        b"Start time,2024-05-01 08:00,\nVolume (L),2,\nTime (h),pH,DO\n0,7,42\n1,6,43\n"
        b"Time (h),pH,DO\n2,5,44\n3,4,45"
    )
    draft = propose(data)
    result = execute(data, answer(draft, {draft.questions[0].id: "join"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 42, 6, 43, 5, 44, 4, 45]
