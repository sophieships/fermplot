import pytest

from app.core.layout_profile import answer, execute, propose, select_series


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
        {"column": 1, "reason": "questionable", "count": 1, "rows": [4]},
    ]


@pytest.mark.parametrize("placeholder", ["-999", "9999", "-9999"])
def test_confirm_a_repeated_placeholder_once(placeholder):
    data = f"Time (h),DO (%)\n0,50\n1,{placeholder}\n2,{placeholder}\n3,48".encode()
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "omit"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [50, 48]
    (group,) = result["metadata"]["accounting"]["omissions"]
    assert (
        group["reason"],
        group["count"],
        group["items"][0]["row"],
        group["items"][0]["end_row"],
    ) == ("confirmed missing code", 2, 3, 4)
    kept = execute(data, answer(draft, {question.id: "keep"}), timezone=None)
    assert [r["value_raw"] for r in kept["raw_records"]] == ["50", placeholder, placeholder, "48"]


def test_a_disconnected_probe_can_be_left_out_even_once():
    data = b"Time (h),DO (%),Comment\n0,47,\n1,-9999,probe disconnected\n2,45,"
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "omit"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [47, 45]


@pytest.mark.parametrize("header", ["Status", "DO Status", "DataQuality", "Flags", "Quality"])
def test_quality_words_include_punctuation_and_exclude_bad_sensor_values(header):
    data = f'Time (h),DO (%),{header}\n0,40,Good\n1,-999,"Bad, comm failure"\n2,45,Good'.encode()
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [40, 45]


@pytest.mark.parametrize(
    ("header", "rows"),
    [
        ("DO (%),pH,Quality", "40,7,Good|-999,3.2,Bad|42,6,Good"),
        ("Tag,Quality,Value", "DO,Good,40|pH,Bad,-999|DO,Good,42"),
        (
            "Tag,Value,Description,Quality",
            "DO,40,DO probe,Good|pH,-999,pH probe,Bad|DO,42,DO probe,Good",
        ),
        ("Quality,DO (%)", "Good,40|Bad,-999|Good,42"),
        ("Tag,Value,Quality Status", "DO,40,Good|pH,-999,Bad|DO,42,Good"),
        ("DO.PV,DO.Quality", "40,216|-999,0|42,192"),
    ],
)
def test_quality_follows_measurement_roles(header, rows):
    lines = [f"2025-06-01T0{i}:00:00Z,{row}" for i, row in enumerate(rows.split("|"))]
    data = "\n".join([f"Timestamp,{header}", *lines]).encode()
    result = execute(data, answer(propose(data), {}), timezone="UTC")
    expected = [40, 7, 42, 6] if "pH" in header else [40, 42]
    assert [r["value_numeric"] for r in result["raw_records"]] == expected


def test_adjacent_quality_pairs_skip_empty_cells_and_keep_uncertain_readings():
    data = (
        b"Time (h),DO,Quality,pH,Quality\n0,40,216,7,255\n1,-999,12,6,90\n2,,,4,193\n3,42,192,5,1"
    )
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [40, 7, 6, 4, 42]
    assert result["raw_records"][2]["raw_metadata"] == {"questionable": True}


@pytest.mark.parametrize(("good", "bad"), [("True", "False"), ("1", "0")])
def test_binary_codes_require_a_direction(good, bad):
    data = f"Time (h),pH,Quality\n0,7,{good}\n1,4,{bad}".encode()
    draft = propose(data)
    (question,) = draft.questions
    assert [o.id for o in question.options] == ["zero_bad", "zero_good"]
    result = execute(data, answer(draft, {question.id: "zero_bad"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7]


def test_quality_question_counts_codes_before_the_user_assigns_meanings():
    draft = propose(b"Time (h),pH,Quality\n0,7,0\n1,6,1\n2,5,0\n3,4,0")
    (question,) = draft.questions
    assert question.evidence[0].text == "Quality · 0 (3), 1 (1) · 4 readings"


def test_unknown_quality_codes_can_be_omitted_or_flagged():
    data = b"Time (h),pH,Quality\n0,7,X\n1,6,Y"
    draft = propose(data)
    (question,) = draft.questions
    assert [o.id for o in question.options] == ["flag", "exclude", "ignore"]
    result = execute(data, answer(draft, {question.id: "flag"}), timezone=None)
    assert result["metadata"]["accounting"]["source_marks"] == [
        {"column": 1, "reason": "questionable", "count": 2, "rows": [2, 3]}
    ]
    ignored = execute(data, answer(draft, {question.id: "ignore"}), timezone=None)
    assert [r["value_numeric"] for r in ignored["raw_records"]] == [7, 6]


def test_unspecific_sample_quality_can_be_left_as_text():
    data = b"Time (h),DO,Sample Quality\n0,45,Good\n1,42,Bad"
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "ignore"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [45, 42]


def test_clock_choice_does_not_hide_missing_codes():
    data = (
        b"Timestamp,Time (h),DO (%)\n2024-05-01T00:00:00Z,0,45\n"
        b"2024-05-01T01:00:00Z,1,-999\n2024-05-01T02:00:00Z,2,-999"
    )
    draft = propose(data)
    clock, missing = draft.questions
    result = execute(data, answer(draft, {clock.id: "1", missing.id: "omit"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [45]


def test_missing_codes_in_a_constant_column_offered_as_a_measurement():
    data = b"Time (h),pH,DO (%)\n0,6,-999\n1,7,-999"
    draft = propose(data)
    (missing,) = draft.questions
    result = execute(data, answer(draft, {missing.id: "omit"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [6, 7]


@pytest.mark.parametrize(
    ("header", "rows", "choice"),
    [
        ("R1 DO,R2 DO", "0,40,50|1,-999,45|2,-999,38", "omit"),
        ("R1 DO,R2 DO,Quality", "0,40,50,0|1,41,45,0|2,42,38,0", "zero_good"),
    ],
)
def test_quality_does_not_bypass_the_vessel_choice(header, rows, choice):
    data = (f"Time (h),{header}\n" + rows.replace("|", "\n")).encode()
    draft = propose(data)
    split, quality = draft.questions
    layout = answer(draft, {split.id: "vessels", quality.id: choice})
    result = execute(data, select_series(layout, "R2"), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [50, 45, 38]


def test_a_binary_quality_choice_does_not_redefine_the_other_probes_opc_codes():
    data = b"Time (h),pH,pH Quality,DO,DO Quality\n0,7,0,41,192\n1,5,1,-999,0"
    draft = propose(data)
    (binary,) = draft.questions
    result = execute(data, answer(draft, {binary.id: "zero_good"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 41]


def test_unrelated_numeric_program_status_does_not_mark_the_entire_row():
    data = b"Time (h),pH,custom_prog_status\n0,7,0.0\n1,5,0.0"
    draft = propose(data)
    (role,) = draft.questions
    result = execute(data, answer(draft, {role.id: "identifier"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 5]


def test_declared_missing_code_keeps_the_gap_and_names_the_exact_cell():
    data = b"Time (h),pH,DO (%)\n0,7,40\n1,6,-9999\n2,5,45"
    layout = answer(propose(data), {})
    layout = layout.model_copy(
        update={"number": layout.number.model_copy(update={"missing": ("-9999",)})}
    )
    result = execute(data, layout, timezone=None)
    assert [
        (r["column_name"], r["value_numeric"])
        for r in result["raw_records"]
        if r["time_hours"] == 1
    ] == [("pH", 6), ("DO (%)", None)]
    accounting = result["metadata"]["accounting"]
    assert accounting["omitted_channels"] == []
    (group,) = accounting["omissions"]
    assert group["reason"] == "declared missing code"
    assert group["items"][0]["channel"] == "DO (%)"
    assert group["items"][0]["cell"] == "R3C3"
