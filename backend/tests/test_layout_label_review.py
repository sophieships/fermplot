"""Keep the physical cells and the selected series together through review and execution."""

from datetime import UTC, datetime

import pytest

from app.core.layout_profile import LayoutRefusal, answer, execute, list_series, propose


def _read(text, *choices):
    data = text.encode()
    draft = propose(data)
    answers = dict(zip([q.id for q in draft.questions], choices, strict=True))
    return execute(data, answer(draft, answers), timezone="UTC")


@pytest.mark.parametrize(
    ("name", "hours"),
    [
        ("Temps d’incubation en heures", 60),
        ("Temps d'incubation en minutes", 1),
        ("Tid (t)", 60),
        ("Tiempo (horas)", 60),
        ("Temps (jours)", 1440),
        ("time_h", 60),
    ],
)
def test_full_time_words_and_final_suffixes(name, hours):
    result = _read(f"{name},pH\n0,7\n60,6")
    assert [r["time_hours"] for r in result["raw_records"]] == [0, hours]


@pytest.mark.parametrize("name", ["Temps d’échantillonnage", "Time after d-glucose pulse"])
def test_fragments_do_not_supply_a_scale(name):
    result = _read(f"{name},pH\n0,7\n60,6", "min")
    assert [r["time_hours"] for r in result["raw_records"]] == [0, 1]


def test_inverse_hours_are_not_a_clock():
    result = _read("D (h-1),Time (h),X (g/L)\n0.1,0,2\n0.2,1,3")
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, 0.1),
        (0, 2),
        (1, 0.2),
        (1, 3),
    ]


@pytest.mark.parametrize(
    "header",
    [
        "Type",
        "Kind",
        "Class",
        "Sample type",
        "Description",
        "Unit",
        "Sample",
        "Validation",
        "Status",
    ],
)
def test_staggered_labels_are_a_series_choice(header):
    result = _read(
        f"{header},Timestamp,pH\nF1,2025-06-01T08:00:00Z,7\nF2,2025-06-01T08:05:00Z,6\nF1,2025-06-01T12:00:00Z,8\nF2,2025-06-01T12:05:00Z,5",
        "0:F2",
    )
    assert [(r["ts_utc"].minute, r["value_numeric"]) for r in result["raw_records"]] == [
        (5, 6),
        (5, 5),
    ]


@pytest.mark.parametrize("label", ["QC", "Calibrator", "Solvent blank", "Media blank"])
@pytest.mark.parametrize("failed", ["fail", "failed", "excluded"])
def test_one_exclusion_choice_covers_two_label_columns(label, failed):
    result = _read(
        f"Time (h),Type,pH,Validation\n0,sample,6,Valid\n1,{label},88,Valid\n2,sample,96,{failed}\n3,sample,7,Valid",
        "reject",
    )
    assert [r["value_numeric"] for r in result["raw_records"]] == [6, 7]
    (group,) = result["metadata"]["accounting"]["omissions"]
    assert [(item["cell"], item["text"]) for item in group["items"]] == [
        ("R3C2", label),
        ("R4C4", failed),
    ]


def test_both_unknown_label_columns_are_offered_in_one_choice():
    data = b"Time (h),Class,Status,pH\n0,A,F1,7\n1,A,F2,6\n2,B,F1,8\n3,B,F2,5"
    draft = propose(data)
    (question,) = draft.questions
    for key, expected in [("1:A", [7, 6]), ("2:F1", [7, 8]), ("none", [7, 6, 8, 5])]:
        result = execute(data, answer(draft, {question.id: key}), timezone=None)
        assert [r["value_numeric"] for r in result["raw_records"]] == expected


@pytest.mark.parametrize(
    ("mark", "choice"), [("sample", None), ("rejected", "reject"), ("QC", "controls")]
)
def test_one_restart_for_all_channels_even_with_a_skipped_first_tag(mark, choice):
    data = (
        "Time (h),Vessel,Tag,Value,Type\n0,A,DO,40,sample\n0,A,pH,7,sample\n1,A,DO,41,sample\n1,A,pH,6,sample\n"
        f"0,A,DO,42,{mark}\n0,A,pH,8,sample\n1,A,DO,43,sample\n1,A,pH,9,sample"
    ).encode()
    draft = propose(data)
    layout = answer(
        draft, {q.id: "group1" if q.kind == "series" else choice for q in draft.questions}
    )
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == (
        [42, 8, 43, 9] if not choice else [8, 43, 9]
    )
    assert list_series(data, layout.model_copy(update={"series": None})) == [
        ("A · run 1", 4),
        ("A · run 2", 3 if choice else 4),
    ]


def test_reference_only_zero_does_not_start_a_run():
    result = _read(
        "Time (h),Vessel,pH,Type\n0,A,7,sample\n1,A,6,sample\n0,A,99,blank\n2,A,8,sample",
        "controls",
    )
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 6, 8]


def test_low_status_codes_need_a_decision_and_cannot_erase_a_file():
    text = "Time (h),pH,Status\n0,6,0\n1,7,1\n2,8,2\n3,9,3"
    records = _read(text, "flag")["raw_records"]
    assert [r["value_numeric"] for r in records] == [6, 7, 8, 9]
    assert all(r["raw_metadata"]["questionable"] for r in records)
    assert _read(text, "exclude")["error_context"]["reason"] == "no_readings"


def test_placeholder_review_checks_kept_rows_of_paired_sensors():
    result = _read("Time (h),DO,Quality\n0,40,Good\n1,-999,Good\n2,-999,Good\n3,-999,Bad", "omit")
    assert [r["value_numeric"] for r in result["raw_records"]] == [40]
    assert [item["count"] for item in result["metadata"]["accounting"]["omissions"]] == [2, 1]


def test_acquisition_clock_needs_consent():
    result = _read("Acquisition Time,pH\n2025-02-01T08:00:00Z,7\n2025-02-01T09:00:00Z,6", "process")
    assert result["raw_records"][1]["ts_utc"] == datetime(2025, 2, 1, 9, tzinfo=UTC)
    elapsed = _read("Run duration (h),pH\n0,6\n1,8", "process")
    assert [r["time_hours"] for r in elapsed["raw_records"]] == [0, 1]


@pytest.mark.parametrize("headers", ["OD avg,OD stdev,n", "Mean,SD,Replicates", "Mean,SD,Count"])
def test_summary_statistics_with_counts_are_not_read_as_measurements(headers):
    with pytest.raises(LayoutRefusal, match="averages"):
        propose(f"Time (h),{headers}\n1,4,0.1,3\n2,8,0.2,4".encode())


@pytest.mark.parametrize(
    ("label", "first", "second"),
    [("Cell count", 20, 25), ("N (rpm)", 100, 150), ("n", 1.3, 1.4), ("count", 20000, 40000)],
)
def test_particle_diameters_are_not_a_summary(label, first, second):
    result = _read(
        f"Time (h),{label},Average diameter,Std diameter,Viability\n1,{first},9,1,99\n2,{second},8,2,97"
    )
    assert [r["value_numeric"] for r in result["raw_records"]] == [
        first,
        9,
        1,
        99,
        second,
        8,
        2,
        97,
    ]


def test_reactor_labels_in_a_long_table_are_not_physical_units():
    result = _read("Time (h),Unit,Tag,Value\n0,R1,DO,40\n1,R2,DO,41\n2,R1,pH,7\n3,R2,pH,8", "1:R2")
    assert [(r["value_numeric"], r["unit_raw"]) for r in result["raw_records"]] == [
        (41, None),
        (8, None),
    ]


def test_rejected_restart_advances_even_if_no_tag_at_zero_survives():
    result = _read(
        "Vessel,Time (h),pH,Validation\nA,0,7,pass\nA,2,8,pass\nA,0,99,failed\nA,1,6,pass",
        "group1",
        "reject",
    )
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [(1, 6)]


def test_no_success_for_a_file_of_bad_readings_and_one_missing_marker():
    result = _read("Time (h),pH,Quality\n0,7,Bad\n1,8,Bad\n2,NA,Good")
    assert result["error_code"] == "no_rows_parsed"


def test_low_codes_with_an_opc_byte_have_one_interpretation():
    result = _read("Time (h),pH,Status\n0,7,0\n1,8,64\n2,6,192")
    assert [r["value_numeric"] for r in result["raw_records"]] == [8, 6]
    assert result["raw_records"][0]["raw_metadata"] == {"questionable": True}
    assert result["metadata"]["accounting"]["omissions"][0]["items"][0]["cell"] == "R2C2"


@pytest.mark.parametrize("name", ["Day 3", "Hour 24", "g/L/hour", "mL/day", "IVCD (cell day/mL)"])
def test_a_monotone_first_measurement_is_not_a_clock(name):
    result = _read(f"{name},Time (h),pH\n3,0,7\n5,2,8")
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, 3),
        (0, 7),
        (2, 5),
        (2, 8),
    ]


@pytest.mark.parametrize("header", ["Sample ID", "Bottle", "Sample name"])
def test_samples_at_one_time_each_do_not_split_the_run(header):
    data = f"Time (h),{header},Tag,Value\n0,S1,A,6\n0,S1,B,3\n1,S2,A,7\n1,S2,B,4".encode()
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [6, 3, 7, 4]


@pytest.mark.parametrize(
    ("heading", "first", "last"),
    [
        ("Phase", "Batch", "Feed"),
        ("Stage", "Batch", "Feed"),
        ("Operator", "A", "B"),
        ("Valve 2", "Open", "Closed"),
        ("Pump state", "On", "Off"),
    ],
)
def test_changing_state_is_optional_only_on_a_continuous_clock(heading, first, last):
    data = f"Time (h),{heading},pH\n0,{first},7\n1,{last},6".encode()
    draft = propose(data)
    result = execute(data, answer(draft, {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7, 6]
    selected = execute(data, answer(draft, {"series": f"1:{last}"}), timezone=None)
    assert [r["value_numeric"] for r in selected["raw_records"]] == [6]
    assert [q.kind for q in propose(data.replace(b"\n1,", b"\n0,")).questions] == ["series"]


@pytest.mark.parametrize("label", ["Type", "Vessel", "Reactor"])
def test_one_row_per_unknown_label_or_vessel_still_asks(label):
    draft = propose(f"Time (h),{label},pH\n0,F1,7\n1,F2,6".encode())
    assert [q.kind for q in draft.questions] == ["series"]


@pytest.mark.parametrize("tag", ["A", "1"])
def test_reactor_choice_keeps_all_tag_readings_and_their_units(tag):
    data = (
        f"Time (h),Reactor,Tag,Value,Unit\n0,R1,{tag},5,g/L\n0,R1,2,6,%\n"
        f"0,R2,{tag},7,g/L\n0,R2,2,8,%"
    ).encode()
    draft = propose(data)
    (question,) = draft.questions
    result = execute(data, answer(draft, {question.id: "1:R2"}), timezone=None)
    assert [
        (r["column_name"], r["unit_raw"], r["value_numeric"]) for r in result["raw_records"]
    ] == [(tag, "g/L", 7), ("2", "%", 8)]


def test_competing_reactor_and_batch_labels_still_need_review():
    data = b"Time (h),Reactor,Batch,Tag,Value\n0,R1,A,X,2\n0,R1,B,Y,3\n0,R2,A,X,4"
    (question,) = propose(data).questions
    assert (question.kind, question.columns) == ("series", (1, 2))


@pytest.mark.parametrize("times", [(0, 2), (3, 4)])
def test_sample_ids_do_not_hide_the_equipment_column(times):
    data = (
        f"Sample,Age (h),Unit,pH\nS1,0,Bench,7\nS2,2,Bench,6\n"
        f"S3,{times[0]},Pilot,8\nS4,{times[1]},Pilot,5"
    ).encode()
    draft = propose(data)
    (question,) = draft.questions
    layout = answer(draft, {question.id: "2:Pilot"})
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [8, 5]


def test_sample_ids_leave_phase_editable_on_a_continuous_clock():
    data = b"Time (h),Sample ID,Phase,pH\n0,S1,Batch,7\n1,S2,Feed,6"
    draft = propose(data)
    assert not draft.questions
    result = execute(data, answer(draft, {"series": "2:Feed"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [6]
