"""Late evidence changes the questions even after the display sample is complete."""

from datetime import UTC, datetime, timedelta

import pytest

from app.core.layout_profile import propose_sheet, read_sheet


def _draft(header, rows):
    return propose_sheet(read_sheet("\n".join([header, *rows]).encode(), draft=True))


def test_late_grouped_number_needs_a_decimal_choice():
    start = datetime(2026, 1, 18, tzinfo=UTC)
    rows = [
        f"{start + timedelta(minutes=i):%d.%m.%Y %H:%M:%S};{1200 + i % 10};{1000 + i % 5}"
        for i in range(3000)
    ]
    rows.append("20.01.2026 02:00:00;1.299;1000")
    draft = _draft("Zeit;Drehzahl (rpm);Druck (mbar)", rows)
    (question,) = draft.questions
    assert question.kind == "decimal"
    assert [option.id for option in question.options] == [".", "grouping"]
    assert question.evidence[0].row == 3002


@pytest.mark.parametrize("later", [["3000;R2;7,1", "3001;R1;7,3"], ["0;R2;7,1", "1;R2;7,3"]])
def test_late_vessel_names_offer_a_split(later):
    rows = [f"{i};R1;7,{i % 10}" for i in range(3000)]
    draft = _draft("Time (min);Vessel;pH", rows + later)
    (question,) = draft.questions
    assert question.kind == "series"
    assert [option.id for option in question.options] == ["1:R1", "1:R2"] + (
        ["none"] if later[0].startswith("3000") else []
    )


def test_late_event_and_first_fraction_settle_columns_and_decimal():
    rows = [f"{i};{6 + i % 2};" for i in range(4000)]
    draft = _draft("Time (min);pH;Event", [*rows, "4000;7,5;Feed", "4001;7,2;Stop"])
    assert not draft.questions
    assert draft.fields["number.decimal"] == ","
    assert draft.fields["columns.2"] == {"role": "unread", "reason": "text"}


def test_only_untimed_labels_are_offered_for_exclusion():
    header = "Time (min);pH;Event"
    rows = [f"{i};7,{i % 10};" for i in range(3000)]
    (question,) = _draft(header, [*rows, ";7,1;Mean"]).questions
    assert question.kind == "unread_rows"
    assert question.options[0].label == "Leave out rows labelled Mean"
    assert not _draft(header, [";7,0;Cal", "0;7,2;Start", *rows[1:], "3000;7,0;Cal"]).questions
