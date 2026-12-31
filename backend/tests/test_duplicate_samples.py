import pytest

from app.core.assay_rows import AssayCSVError
from app.core.layout_profile import LayoutRefusal, answer, execute, propose, read_samples
from app.services.assay_csv import parse_assay_csv
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, profile

HEADER = b"Time (h),Sample ID,Glucose (g/L),Acetate (g/L)\n"
BODY = b"0,V01-S01,21.143,0\n1,V01-S02,21.099,0.005\n"
DRAW = b"1.95,V01-S03,20.857,0.033\n"


def _one_run(data):
    draft = propose(data)
    (series,) = draft.questions
    assert series.kind == "series"
    return answer(draft, {series.id: "none"})


def test_sugar_panel_keeps_the_first_copy_and_reports_the_second_in_both_readers():
    data = HEADER + BODY + DRAW + DRAW
    layout = _one_run(data)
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
    series, q = draft.questions
    assert [o.label for o in q.options] == [
        "Row 4 · Acetate (g/L) 0.033",
        "Row 5 · Acetate (g/L) 0.034",
    ]
    with pytest.raises(LayoutRefusal, match="not answered"):
        answer(draft, {series.id: "none"})
    resolved = answer(draft, {series.id: "none", q.id: "5"})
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


def test_complementary_samples_keep_both_analytes_and_skip_only_a_selected_cell():
    data = HEADER + BODY.splitlines(keepends=True)[0] + b"1,S2,18,\n1,S2,,0.4\n"
    layout = _one_run(data)
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]][-2:] == [18, 0.4]
    data += b"1,S2,19,\n"
    proposal = propose(data)
    series, q = proposal.questions
    result = execute(data, answer(proposal, {series.id: "none", q.id: "3"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]][-2:] == [18, 0.4]


@pytest.mark.parametrize(
    ("label", "a", "b", "value"), [("Detector", "RI", "UV", 18), ("Method", "HPLC", "YSI", 18.3)]
)
def test_source_labels_distinguish_results(label, a, b, value):
    data = f"Time (h),Sample Name,Glucose (g/L),{label}\n0,S1,24,{a}\n1,S2,18,{a}\n1,S2,{value},{b}\n".encode()
    rows = execute(data, _one_run(data), timezone=None)["raw_records"]
    assert [r["value_numeric"] for r in rows] == [24, 18, value]


@pytest.mark.parametrize("sample", ["Sample", "Sample ID"])
@pytest.mark.parametrize(
    "rows",
    [
        "0,Flask A,0.1\n0,Flask B,0.11\n2,Flask A,0.5\n2,Flask B,0.6",
        "0,WT,0.1\n2,WT,0.5\n0,dKO,0.11\n2,dKO,0.6",
    ],
)
def test_repeating_sample_labels_can_separate_flasks(sample, rows):
    data = f"Time (h),{sample},OD600\n{rows}\n".encode()
    draft = propose(data)
    (q,) = draft.questions
    layout = answer(draft, {q.id: q.options[0].id})
    assert [r["value_numeric"] for r in execute(data, layout, timezone=None)["raw_records"]] == [
        0.1,
        0.5,
    ]


@pytest.mark.parametrize("marker", ["NA", "ND", "<0.1", ""])
def test_missing_or_censored_values_do_not_compete(marker):
    data = HEADER + f"0,S1,20.1,{marker}\n0,S1,{marker},0.1\n1,S2,19,0.2\n".encode()
    result = execute(data, _one_run(data), timezone=None)
    assert [
        r["value_numeric"] for r in result["raw_records"] if r["value_numeric"] is not None
    ] == [20.1, 0.1, 19, 0.2]


def test_id_and_name_together_identify_one_sample():
    data = b"Time (h),Sample ID,Sample Name,Glucose (g/L)\n9,L-001,F1 1h,20\n10,L-002,F1 2h,18\n10,L-002,F1 2h,12\n"
    draft = propose(data)
    series, q = draft.questions
    chosen = answer(draft, {series.id: "none", q.id: "4"})
    assert [r["value_numeric"] for r in execute(data, chosen, timezone=None)["raw_records"]] == [
        20,
        12,
    ]
    exact = data.replace(b",12", b",18")
    read = execute(exact, _one_run(exact), timezone=None)
    assert read["metadata"]["accounting"]["omissions"][0]["items"][0]["note"] == "same as row 3"


def test_only_the_selected_vessels_sample_conflict_needs_a_choice():
    data = b"Time (h),Sample ID,Vessel,pH\n0,S1,A,5\n1,S2,A,6\n1,S2,B,7\n1,S2,A,8\n"
    draft = propose(data)
    series, conflict = draft.questions
    b = answer(draft, {series.id: "2:B"})
    assert [r["value_numeric"] for r in execute(data, b, timezone=None)["raw_records"]] == [7]
    a = answer(draft, {series.id: "2:A", conflict.id: "5"})
    assert [r["value_numeric"] for r in execute(data, a, timezone=None)["raw_records"]] == [5, 8]


def test_conflicting_sample_analyte_is_rejected_with_both_rows(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,method\n"
        "S-1,8,glucose,4,g/L,HPLC\n"
        "S-1,8,glucose,4.5,g/L,HPLC\n"
    )
    with pytest.raises(AssayCSVError) as error:
        parse_assay_csv(path)
    assert error.value.code == "assay_duplicate_result"
    assert error.value.context["row"] == 3
    assert error.value.context["previous_row"] == 2
    assert "Rows 2 and 3 repeat glucose for sample S-1. Which row counts?" in str(error.value)


def test_duplicate_identity_includes_only_declared_repeat_columns(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,aliquot,repeat\n"
        "S10,10,glucose,5,g/L,,2\nS10,10,glucose,5.4,g/L,,2\n"
    )
    with pytest.raises(AssayCSVError) as error:
        parse_assay_csv(path)
    assert error.value.context == {
        "row": 3,
        "previous_row": 2,
        "sample_code": "S10",
        "analyte": "glucose",
        "aliquot": None,
        "repeat": 2,
    }
    assert str(error.value).startswith(
        "Rows 2 and 3 repeat glucose for sample S10. Shared repeat fields are aliquot blank, repeat 2."
    )


def test_two_methods_retain_their_results_in_a_plain_assay_file(write_csv):
    rows = parse_assay_csv(
        write_csv(
            "sample_code,sample_time_hours,analyte,value,unit,method\n"
            "S1,10,glucose,18,g/L,HPLC\nS1,10,glucose,18.3,g/L,YSI\n"
        )
    )
    assert [(row.method, row.value) for row in rows] == [("HPLC", 18), ("YSI", 18.3)]


@pytest.mark.parametrize("marker", ["#N/A", "NA", "ND", "<0.05"])
def test_exact_copies_of_markers_are_removed_before_repeats(write_csv, marker):
    data = f"A,0,{marker},1\nA,0,{marker},1\nA,0,{marker},2\nB,72,7.4,1\n"
    samples = profile(
        ["Sample", "Time (h)", "Glucose", "repeat"],
        [SAMPLE_CODE, HOURS, analyte("glucose", "g/L"), {"role": "repeat"}],
        target="samples",
    )
    wide = read_samples(
        ("Sample,Time (h),Glucose,repeat\n" + data).encode(), samples, timezone=None
    )
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,repeat\n"
        + "".join(
            f"{code},{hour},glucose,{text},g/L,{repeat}\n"
            for code, hour, text, repeat in (row.split(",") for row in data.splitlines())
        )
    )
    for read in (wide, parse_assay_csv(path)):
        assert [(r.row_number, r.repeat_ordinal) for r in read.rows] == [(2, 1), (4, 2), (5, 1)]
        assert sum(g["count"] for g in read.omissions if g["code"] == "duplicate_sample") == 1
        if marker != "<0.05":
            assert [r.value_text for r in read.rows] == [marker, marker, None]
            assert sum(g["count"] for g in read.omissions) == 3


def test_empty_assay_cell_is_distinct_from_a_missing_final_reading(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "A,70,glucose,7.4,g/L\nB,72,glucose,#N/A,g/L\nC,74,glucose,,g/L\n"
    )
    read = parse_assay_csv(path)
    assert [(r.sample_time_hours, r.value, r.value_text) for r in read.rows] == [
        (70, 7.4, None),
        (72, None, "#N/A"),
    ]
    assert read.omissions[0]["items"][0]["cell"] == "R3C4"
