import pytest

from app.core.layout_profile import LayoutRefusal, answer, execute, propose


def _export(*rows: str) -> bytes:
    return "\n".join(
        ["BioLector", "Type;Time (h);pH", "K;init;0;1", "M;0;6.5", *rows, "M;1;6.7"]
    ).encode()


@pytest.mark.parametrize(
    ("extra", "omitted"), [((), [3]), (("R;reset",), [3, 5]), (("R;1;9", "K"), [3, 5, 6])]
)
def test_confirm_record_types_and_keep_source_rows(extra, omitted):
    data = _export(*extra)
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "unread"}), timezone=None)

    assert result["success"], result.get("error")
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, 6.5),
        (1, 6.7),
    ]
    accounting = result["metadata"]["accounting"]
    assert accounting["unread_row_numbers"] == omitted
    assert accounting["rows_unread"] == len(omitted)
    assert accounting["unread_sample"][0] == {"row": 3, "cells": ["K", "init", "0", "1"]}


@pytest.mark.parametrize(
    ("row", "failure"),
    [("X;2;9", "record_type"), ("M;2", "field_count"), ('K;"broken', "tokenize")],
)
def test_refuse_bad_records_during_setup_and_reuse(row, failure):
    data = _export(row)
    with pytest.raises(LayoutRefusal) as caught:
        propose(data)
    assert caught.value.context["row"] == 5

    layout = answer(propose(_export()), {"q1": "unread"})
    result = execute(data, layout, timezone=None)
    context = result["error_context"]
    assert (context["row"], context["failure"]) == (5, failure)


def test_record_type_must_still_be_present_on_reuse():
    layout = answer(propose(_export("R")), {"q1": "unread"})
    result = execute(_export(), layout, timezone=None)
    assert result["error_context"]["text"] == "R"
