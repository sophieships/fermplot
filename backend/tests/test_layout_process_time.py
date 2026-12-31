import pytest

from app.core.layout_profile import answer, execute, propose, propose_workbook, survey_workbook
from tests.workbook_fixtures import one_sheet


@pytest.mark.parametrize("clock", ["Prozesszeit [h]", "Laufzeit (h)", "Tid efter podning (timer)"])
def test_local_clock_name_keeps_measurements(clock):
    data = f"Sample,{clock},pH\nS1,0,7.2\nS2,1,6.9".encode()
    draft = propose(data)
    result = execute(data, answer(draft, {draft.questions[0].id: "none"}), timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, 7.2),
        (1, 6.9),
    ]


def test_time_dimension_in_preamble_asks_the_horizontal_scale():
    data = (
        b"Time\t00:00:00\t00:00:00\nX_Dimension\tTime\tTime\n***End***\n"
        b"X_Value\tTorque (N.m)\tDO (%)\tComment\n0\t1\t60\t\n1800\t2\t50\t"
    )
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "s"}), timezone=None)
    assert [r["time_hours"] for r in result["raw_records"]] == [0, 0, 0.5, 0.5]


def test_transposed_sample_names_cannot_obscure_culture_age():
    data = one_sheet(
        [["Assay", "Tube", "T1", "T2"], [None, "Age (h)", 1, 2], [None, "Glucose (g/L)", 8, 7]]
    )
    draft = propose_workbook(data, survey_workbook(data)).proposal
    (question,) = draft.questions
    assert "Tube" in question.evidence[0].text
    result = execute(data, answer(draft, {question.id: "across"}), timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (1, 8),
        (2, 7),
    ]


def test_rejected_injection_is_listed_and_the_accepted_repeat_is_read():
    data = (
        "Échantillon,Culture (h),Inj.,Composé,Quantité,Unité,Validation\n"
        "A,1,1,Glucose,2,g/L,Validée\nA,1,1,Product,99,g/L,Rejetée\n"
        "A,1,2,Product,3,g/L,Validée\nB,2,1,Glucose,1,g/L,Validée"
    ).encode()
    draft = propose(data)
    chosen = {"shape": "3:4", "unread_rows": "reject", "series": "none"}
    result = execute(
        data, answer(draft, {q.id: chosen[q.kind] for q in draft.questions}), timezone=None
    )
    assert [(r["column_name"], r["value_numeric"]) for r in result["raw_records"]] == [
        ("Glucose", 2),
        ("Product", 3),
        ("Glucose", 1),
    ]
    assert result["metadata"]["accounting"]["unread_row_numbers"] == [3]


def test_repeated_metadata_between_tables_is_outside_the_readings():
    data = one_sheet(
        [
            ["Timestamp", "20251212_143133"],
            ["Plate", 1],
            [],
            ["Time (h)", "pH"],
            [0, 7],
            [1, 6],
            [],
            ["Timestamp", "20251212_143133"],
            ["Plate", 2],
            [],
            ["Time (h)", "pH"],
            [0, 9],
            [1, 8],
        ]
    )
    draft = propose_workbook(data, survey_workbook(data)).proposal
    (question,) = draft.questions
    assert "metadata 8–9 left out" in question.evidence[1].text
    result = execute(data, answer(draft, {question.id: "separate"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 6]


def test_temps_with_a_temperature_unit_beside_a_clock_is_a_measurement():
    data = "Time (h),Temps (°C),pH\n0,25,7\n1,27,6".encode()
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [(r["column_name"], r["value_numeric"]) for r in result["raw_records"]] == [
        ("Temps (°C)", 25),
        ("pH", 7),
        ("Temps (°C)", 27),
        ("pH", 6),
    ]


def test_temps_as_the_only_clock_keeps_the_unit_question():
    data = b"Temps,pH\n0,7\n60,6"
    draft = propose(data)
    (question,) = draft.questions
    assert question.kind == "elapsed_unit"
    result = execute(data, answer(draft, {question.id: "min"}), timezone=None)
    assert [r["time_hours"] for r in result["raw_records"]] == [0, 1]
