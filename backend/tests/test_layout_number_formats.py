import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.proposal import answer
from app.core.layout_profile.proposer import propose
from app.core.source_interpretation import current_interpretation
from app.services.assay_csv import parse_assay_csv
from tests.layout_profile_fixtures import HOURS, profile, value
from tests.workbook_fixtures import PERCENT, Cell, one_sheet, read_ok, sheet_profile


@pytest.mark.parametrize("token", ["1,234.5", "1.234,5", "1 234,5", "1\u202f234,5", "1'234.5"])
def test_grouping_and_decimal_are_inferred_together(token):
    data = f"Time (h);RPM\n0;{token}\n1;1300\n2;1350\n".encode()
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [1234.5, 1300, 1350]


def test_ambiguous_grouping_has_two_executable_answers():
    data = b"Time (h);RPM\n0;1,234\n1;1,235\n"
    draft = propose(data)
    (question,) = draft.questions
    results = []
    for choice in (",", "grouping"):
        layout = answer(draft, {question.id: choice})
        results.append(execute(data, layout, timezone=None)["raw_records"][0]["value_numeric"])
    assert results == [1.234, 1234]


@pytest.mark.parametrize("plain", [0.35, 35])
def test_plain_values_in_excel_percent_columns_are_left_out(plain):
    header = ["Time (h)", "DO (%)"]
    data = one_sheet(
        [header, [0, Cell(0.29, PERCENT)], [1, plain], [2, Cell(0.4, PERCENT)], [3, "45%"]]
    )
    result = read_ok(data, sheet_profile(header, [HOURS, value()]))
    assert [(r["value_numeric"], r["unit_raw"]) for r in result["raw_records"]] == [
        (29, "%"),
        (None, "%"),
        (40, "%"),
        (45, "%"),
    ]
    (group,) = result["metadata"]["accounting"]["omissions"]
    assert (group["items"][0]["cell"], group["items"][0]["text"]) == ("'Vessel 1'!B3", str(plain))


def test_nondetects_are_unavailable_and_limits_keep_their_direction():
    data = b"Time (h),Glucose\n0,1\n1,<0.05\n2,n.d.\n3,>5\n4,2\n"
    result = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [1, None, None, None, 2]
    assert [
        (group["code"], group["items"][0]["text"])
        for group in result["metadata"]["accounting"]["omissions"]
    ] == [("below_detection", "<0.05"), ("not_detected", "n.d."), ("above_detection", ">5")]


def test_wrong_group_width_and_conflicting_percent_are_reported():
    layout = profile(["Time (h)", "Glucose (g/L)"], [HOURS, value()], delimiter="semicolon")
    data = b"Time (h);Glucose (g/L)\n0;2\n1;2,34.5\n2;12%\n3;3\n4;2\n"
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [2, None, None, 3, 2]
    assert [g["items"][0]["text"] for g in result["metadata"]["accounting"]["omissions"]] == [
        "2,34.5",
        "12%",
    ]


def test_an_unlabeled_percent_and_plain_number_need_a_unit():
    header = ["Time (h)", "DO"]
    data = one_sheet([header, [0, Cell(0.29, PERCENT)], [1, 0.35]])
    result = execute(data, sheet_profile(header, [HOURS, value()]), timezone=None)
    assert result["error_context"]["cell"] == "'Vessel 1'!B3"
    assert result["raw_records"] == []


def test_a_different_separator_needs_an_explicit_grouping_choice_even_with_a_known_decimal():
    data = b"Time (h);pH\n0;7.12\n1;7,125\n2;7.13\n"
    draft = propose(data)
    (q,) = draft.questions
    assert q.evidence[0].text == "7,125"
    layout = answer(draft, {q.id: "omit"})
    result = execute(data, layout, timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [7.12, None, 7.13]
    assert result["metadata"]["accounting"]["omissions"][0]["items"][0]["text"] == "7,125"
    grouped = answer(draft, {q.id: "grouping"})
    assert execute(data, grouped, timezone=None)["raw_records"][1]["value_numeric"] == 7125


def test_an_existing_decimal_comma_profile_cannot_enlarge_readings_or_times():
    layout = profile(
        ["Time (h)", "pH", "RPM"], [HOURS, value(), value()], decimal=",", delimiter="semicolon"
    )
    data = b"Time (h);pH;RPM\n0;1.512;1.234.567\n1.250;7;2\n2;1.734;22\n"
    result = execute(data, layout, timezone=None)
    assert [(r["time_hours"], r["value_numeric"]) for r in result["raw_records"]] == [
        (0, None),
        (0, 1234567),
        (2, None),
        (2, 22),
    ]
    assert {
        i["text"] for g in result["metadata"]["accounting"]["omissions"] for i in g["items"]
    } == {"1.512", "7", "2", "1.734"}


def test_saved_grouping_is_refused_when_a_later_cell_proves_decimal_comma():
    draft = propose(b"Time (h);pH\n0;7,125\n1;7,250\n")
    layout = answer(draft, {draft.questions[0].id: "grouping"})
    data = b"Time (h);pH\n0;7,125\n1;7,250\n2;0,975\n3;7,005\n"
    assert execute(data, layout, timezone=None)["error_code"] == "number_group_ambiguous"
    read = execute(data, answer(propose(data), {}), timezone=None)
    assert [r["value_numeric"] for r in read["raw_records"]] == [7.125, 7.25, 0.975, 7.005]


def test_text_percentages_reject_plain_values_and_header_suffixes_preserve_units():
    data = b"Time (h),DO,Glucose (g/L) 2,OD x10\n0,29%,5,0.3\n1,0.35,4,0.4\n2,40%,3,0.5\n"
    result = execute(data, answer(propose(data), {}), timezone=None)
    records = result["raw_records"]
    assert [r["value_numeric"] for r in records if r["column_name"] == "DO"] == [29, None, 40]
    assert records[1]["unit_raw"] == "g/L"
    assert records[1]["channel_descriptor"]["repeat"] == "2"
    assert records[2]["value_numeric"] == 0.3
    assert records[2]["channel_descriptor"]["scale"] == "x10"


def test_missing_sample_is_retained_beside_a_bound_and_a_measured_result(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "A,0,glucose,BDL,g/L\nB,24,glucose,<0.05,g/L\nC,72,glucose,7.4,g/L\n"
    )
    read = parse_assay_csv(str(path), current_interpretation("assay", "UTC"))
    assert [(r.value, r.value_text, r.censoring) for r in read.rows] == [
        (None, "BDL", None),
        (0.05, None, "left"),
        (7.4, None, None),
    ]
    assert read.omissions[0]["items"][0]["cell"] == "R2C4"
