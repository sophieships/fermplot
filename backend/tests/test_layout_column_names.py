import pytest

from app.core.layout_profile import answer, execute, propose, propose_workbook, survey_workbook
from tests.workbook_fixtures import one_sheet


@pytest.mark.parametrize("unit", ["EngineeringUnit", "Eng. Units", "UOM"])
def test_historian_preserves_engineering_units_per_tag(unit):
    data = (
        f"Timestamp,TagName,Value,{unit},Quality\n"
        "2025-02-01T00:00:00Z,Flow,4.1,L/h,0\n"
        "2025-02-01T00:00:00Z,Dilution,0.1,1/h,0\n"
        "2025-02-01T01:00:00Z,Flow,4.3,L/h,0\n"
        "2025-02-01T01:00:00Z,Dilution,0.2,1/h,0"
    ).encode()
    draft = propose(data)
    (quality,) = draft.questions
    layout = answer(draft, {quality.id: "zero_good"})
    result = execute(data, layout, timezone="UTC")
    assert [
        (r["column_name"], r["value_numeric"], r["unit_raw"]) for r in result["raw_records"]
    ] == [
        ("Flow", 4.1, "L/h"),
        ("Dilution", 0.1, "1/h"),
        ("Flow", 4.3, "L/h"),
        ("Dilution", 0.2, "1/h"),
    ]


@pytest.mark.parametrize("name", ["Bottle", "Sample ID", "Échantillon"])
def test_confirm_repeated_sample_codes_belong_to_one_run(name):
    data = f"Time (h),{name},pH\n0,S1,7\n1,S1,7.1\n2,S2,7.2\n3,S2,7.3".encode()
    draft = propose(data)
    (question,) = draft.questions
    layout = answer(draft, {question.id: "none"})
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 7.1, 7.2, 7.3]


@pytest.mark.parametrize("name", ["Sample", "Tube", "Sample name"])
@pytest.mark.parametrize("xlsx", [False, True])
def test_sample_name_separates_identical_times(name, xlsx):
    rows = [
        ["Time (h)", name, "OD600"],
        [0, "R1", 0.1],
        [0, "R2", 0.2],
        [1, "R1", 0.3],
        [1, "R2", 0.5],
    ]
    data = one_sheet(rows) if xlsx else "\n".join(",".join(map(str, r)) for r in rows).encode()
    draft = propose_workbook(data, survey_workbook(data)).proposal if xlsx else propose(data)
    (question,) = draft.questions
    assert [o.id for o in question.options] == ["1:R1", "1:R2", "none"]
    result = execute(data, answer(draft, {question.id: "1:R2"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [0.2, 0.5]


def test_sample_name_separates_restarts_in_a_long_table():
    data = (
        b"Time (h),Sample,Analyte,Value\n0,F1,pH,7\n0,F1,DO,40\n1,F1,pH,6\n"
        b"0,F2,pH,8\n0,F2,DO,45\n1,F2,pH,9"
    )
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "1:F2"}), timezone=None)
    assert [(r["column_name"], r["value_numeric"]) for r in result["raw_records"]] == [
        ("pH", 8),
        ("DO", 45),
        ("pH", 9),
    ]


@pytest.mark.parametrize(
    "headers", ["Vessel,Value", "Flask,Reading", "Batch,Result (g/L)", "Vessel,Value,Unit"]
)
def test_a_vessel_is_offered_only_as_a_series_key(headers):
    unit = ",g/L" if headers.endswith("Unit") else ""
    data = f"Time (h),{headers}\n0,R1,6{unit}\n1,R2,8{unit}\n2,R1,7{unit}\n3,R2,9{unit}".encode()
    draft = propose(data)
    assert [q.kind for q in draft.questions] == ["series"]
    assert [o.id for o in draft.questions[-1].options] == ["1:R1", "1:R2", "none"]
    layout = answer(
        draft, {q.id: "1:R1" if q.kind == "series" else "unread" for q in draft.questions}
    )
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [6, 7]


def test_sample_names_that_do_not_explain_a_restart_are_not_offered():
    data = b"Time (h),Sample name,pH\n0,S1,7\n1,S2,6\n0,S2,5\n1,S3,4"
    (series,) = propose(data).questions
    assert [option.label for option in series.options] == [
        "Time goes back at row 4. Split the file there or add a column that names the run."
    ]


def test_sample_labels_follow_the_readings_when_every_code_is_different():
    data = b"Time (h),Proben-ID,pH\n0,001,7\n1,002,6"
    result = execute(data, answer(propose(data), {}), timezone=None)
    codes = result["metadata"]["accounting"]["sample_codes"]
    assert [(codes[str(r["row_index"])], r["value_numeric"]) for r in result["raw_records"]] == [
        ("001", 7),
        ("002", 6),
    ]


def test_a_split_workbook_keeps_sample_ids_under_a_merged_heading():
    data = one_sheet(
        [
            ["Fermentation group"],
            ["Time", "Vessel", "Sample ID", "Glucose"],
            ["h", None, None, "g/L"],
            [0, "V01", "V01-A", 7],
            [1, "V01", "V01-B", 6],
            [0, "V02", "V02-A", 5],
            [1, "V02", "V02-B", 4],
        ],
        merges=["A1:D1"],
    )
    draft = propose_workbook(data, survey_workbook(data)).proposal
    (series,) = draft.questions
    result = execute(data, answer(draft, {series.id: "1:V02"}), timezone=None)
    codes = result["metadata"]["accounting"]["sample_codes"]
    assert [(codes[str(r["row_index"])], r["value_numeric"]) for r in result["raw_records"]] == [
        ("V02-A", 5),
        ("V02-B", 4),
    ]


@pytest.mark.parametrize("second_tube", ["A1", "A2"])
def test_one_run_does_not_promise_ambiguous_sample_ids(second_tube):
    data = f"Time (h),Sample,Tube,pH\n0,S1,A1,7\n1,S2,{second_tube},6".encode()
    draft = propose(data)
    series = next(q for q in draft.defaults if q.kind == "series")
    assert series.option("none").label == "One run"
    result = execute(data, answer(draft, {}), timezone=None)
    assert "sample_codes" not in result["metadata"]["accounting"]
