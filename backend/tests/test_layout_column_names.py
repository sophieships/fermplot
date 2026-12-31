import pytest

from app.core.layout_profile import answer, execute, propose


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
def test_repeated_sample_codes_do_not_split_one_run(name):
    data = f"Time (h),{name},pH\n0,S1,7\n1,S1,7.1\n2,S2,7.2\n3,S2,7.3".encode()
    layout = answer(propose(data), {})
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 7.1, 7.2, 7.3]
