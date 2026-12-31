from datetime import UTC, datetime

import pytest

from app.core.layout_profile import (
    LayoutRefusal,
    answer,
    execute,
    propose,
    propose_workbook,
    select_series,
    survey_workbook,
)
from tests.workbook_fixtures import one_sheet


def test_french_clock_uses_the_date_through_midnight():
    data = b"Date;Heure UTC;pH\n17/03/2025;23:45:00;7,1\n18/03/2025;00:00:00;7,2"
    result = execute(data, answer(propose(data), {}), timezone="America/Vancouver")
    assert [(r["ts_utc"], r["value_numeric"]) for r in result["raw_records"]] == [
        (datetime(2025, 3, 17, 23, 45, tzinfo=UTC), 7.1),
        (datetime(2025, 3, 18, tzinfo=UTC), 7.2),
    ]


def test_ambiguous_calendar_next_to_utc_clock_asks_for_order():
    data = b"Date,Heure UTC,pH\n01/03/2025,08:00:00,7\n02/03/2025,08:00:00,8"
    draft = propose(data)
    (order,) = draft.questions
    for which, day in [
        ("day_first", datetime(2025, 3, 1, 8, tzinfo=UTC)),
        ("month_first", datetime(2025, 1, 3, 8, tzinfo=UTC)),
    ]:
        result = execute(data, answer(draft, {order.id: which}), timezone=None)
        assert result["raw_records"][0]["ts_utc"] == day


@pytest.mark.parametrize("label", ["pH.SP", "pH Setpoint", "pH target"])
def test_set_a_constant_target_aside_directly(label):
    data = f"Time (h),pH,{label}\n0,6,7\n1,8,7".encode()
    draft = propose(data)
    kept = execute(data, answer(draft, {}), timezone=None)
    assert [r["value_numeric"] for r in kept["raw_records"]] == [6, 7, 8, 7]
    (role,) = draft.defaults
    result = execute(data, answer(draft, {role.id: "setpoint"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [6, 8]


@pytest.mark.parametrize("labels", ["Plate,Well", "Block,Reactor", "Strain,Replicate"])
def test_vessel_identifiers_can_be_compound(labels):
    raw = f"{labels},Time (h),pH\nA,1,0,6\nA,1,1,7\nB,1,0,8\nB,1,1,9\nB,2,0,5\nB,2,1,4".encode()
    draft = propose(raw)
    (group,) = draft.questions
    result = execute(raw, answer(draft, {group.id: "group1"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [8, 9]


def test_return_to_zero_within_a_key_requires_a_run_choice():
    raw = b"Vessel,Time (h),pH\nA,0,6\nA,1,7\nA,0,8\nA,1,9"
    draft = propose(raw)
    group = next(q for q in draft.questions if q.kind == "series")
    assert [o.label for o in group.options] == ["Vessel = A · run 1", "Vessel = A · run 2"]
    result = execute(
        raw,
        answer(draft, {q.id: "group1" if q == group else "unread" for q in draft.questions}),
        timezone=None,
    )
    assert [r["value_numeric"] for r in result["raw_records"]] == [8, 9]


@pytest.mark.parametrize("xlsx", [False, True])
def test_two_different_tables_after_long_notes(xlsx):
    rows = [["instrument notes"]] * 85 + [
        ["Time (h)", "pH"],
        [0, 7],
        [1, 6],
        [],
        ["Age (h)", "DO"],
        [0, 41],
        [1, 42],
    ]
    raw = one_sheet(rows) if xlsx else "\n".join(",".join(map(str, r)) for r in rows).encode()

    def setup(row=None):
        return (
            propose_workbook(raw, survey_workbook(raw), header_row=row).proposal
            if xlsx
            else propose(raw, header_row=row)
        )

    draft = setup()
    (tables,) = draft.questions
    assert [o.table.header_row for o in tables.options] == [86, 90]
    first = execute(raw, answer(draft, {tables.id: tables.options[0].id}), timezone=None)
    assert [r["value_numeric"] for r in first["raw_records"]] == [7, 6]
    second = execute(raw, answer(setup(90), {}), timezone=None)
    assert [(r["row_index"], r["value_numeric"]) for r in second["raw_records"]] == [
        (90, 41),
        (91, 42),
    ]


def test_blank_column_separates_different_tables():
    raw = one_sheet(
        [["Time (h)", "pH", None, "Age (h)", "DO"], [0, 7, None, 1, 41], [1, 6, None, 2, 42]]
    )
    draft = propose_workbook(raw, survey_workbook(raw)).proposal
    (tables,) = draft.questions
    split = answer(draft, {tables.id: "vessels"})
    result = execute(raw, select_series(split, "Column 4"), timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (1, 41),
        (2, 42),
    ]


def test_reference_rows_are_named_and_do_not_enter_the_curve():
    raw = (
        b"Time (h),Sample type,pH\n0,sample,7\n1,blank,0\n2,Standard 1,90\n3,Control,75\n4,sample,6"
    )
    draft = propose(raw)
    (reference,) = draft.questions
    result = execute(raw, answer(draft, {reference.id: "controls"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 6]
    assert result["metadata"]["accounting"]["unread_row_numbers"] == [3, 4, 5]


@pytest.mark.parametrize(
    "instrument", ["Acquisition time", "Retention time", "Integration time", "Run duration"]
)
def test_instrument_time_needs_a_sample_clock(instrument):
    raw = f"{instrument} (min),pH\n1,7\n2,6".encode()
    if instrument in {"Run duration", "Acquisition time"}:
        draft = propose(raw)
        (question,) = draft.questions
        result = execute(raw, answer(draft, {question.id: "process"}), timezone=None)
        assert [r["time_hours"] for r in result["raw_records"]] == [1 / 60, 2 / 60]
    else:
        with pytest.raises(LayoutRefusal, match="sample time"):
            propose(raw)
    raw = f"Culture (h),{instrument} (min),pH\n1,2,7\n2,3,6".encode()
    result = execute(raw, answer(propose(raw), {}), timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (1, 7),
        (2, 6),
    ]


def test_summary_requires_raw_readings():
    with pytest.raises(LayoutRefusal, match="averages"):
        propose(b"Time (h),Mean OD,SD,n\n1,7,0.4,3\n2,6,0.1,3")


def test_a_bare_scale_in_the_first_column_must_be_monotone():
    raw = b"Post inoculation corrected h,pH\n0,7\n1,6"
    result = execute(raw, answer(propose(raw), {}), timezone=None)
    assert [r["time_hours"] for r in result["raw_records"]] == [0, 1]
    assert [q.kind for q in propose(raw + b"\n0,8").questions] == ["time_column"]


def test_tag_descriptions_and_units_are_not_keys():
    raw = b"Time (h),Tag,Tag Description,Value,EngineeringUnit\n0,pH,probe,7,pH\n0,DO,probe 2,45,%\n1,pH,probe,6,pH\n1,DO,probe 2,44,%"
    result = execute(raw, answer(propose(raw), {}), timezone=None)
    assert [(r["value_numeric"], r["unit_raw"]) for r in result["raw_records"]] == [
        (7, "pH"),
        (45, "%"),
        (6, "pH"),
        (44, "%"),
    ]


def test_do_not_treat_a_named_control_culture_as_a_blank():
    data = b"Time (h),Sample,pH\n0,control strain,7\n1,control strain,6"
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 6]


def test_uncertain_target_label_stays_a_column_choice():
    (question,) = propose(b"Time (h),pH,Specific gravity\n0,7,1\n1,6,1").questions
    assert [o.label for o in question.options] == ["Identifier", "Value"]


def test_invalid_calendar_pair_does_not_become_elapsed_time():
    with pytest.raises(LayoutRefusal, match="date order"):
        propose(b"Date,Heure UTC,pH\n31/02/2025,08:00:00,7\n03/01/2025,09:00:00,6")


def test_mean_sd_and_a_process_clock_are_not_enough_to_imply_raw_data():
    data = one_sheet([["Time (h)", "Mean", "SD", "n"], [0, 7, 1, 3], [1, 8, 2, 4]])
    with pytest.raises(LayoutRefusal, match="original readings"):
        propose_workbook(data, survey_workbook(data))
