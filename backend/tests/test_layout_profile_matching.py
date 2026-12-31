"""A file's layout fingerprint, and the reviewed layouts it matches exactly or in part."""

import json

import pytest

from app.core.layout_profile import answer
from app.core.layout_profile.executor import execute
from app.core.layout_profile.fingerprint import fingerprint_layout
from app.core.layout_profile.grammar import LayoutProfile, parse_profile
from app.core.layout_profile.matching import Known, Matches, match
from app.core.layout_profile.proposer import propose_sheet
from app.core.layout_profile.sniff import read_sheet
from app.core.layout_profile.workbook_proposer import propose_workbook
from app.core.layout_profile.workbook_survey import survey_workbook
from app.services.profile_library import entry
from app.services.source_profile_tables import requires_series_review
from tests.layout_profile_fixtures import (
    DAYS,
    HOURS,
    SAMPLE_CODE,
    analyte,
    labelled,
    profile,
    value,
)
from tests.workbook_fixtures import Sheet, one_sheet, sheet_profile, workbook

UNITS_ROW = profile(
    ["Time", "Temperature", "DO"], [HOURS, value(), value()], units="row_below_header"
)
FIRST = b"Run,R-101\nStart,2025-01-06\n\nTime,Temperature,DO\nh,C,%\n0,37.0,40\n1,37.1,38\n"
SECOND = (
    b"Run,R-207\nStart,2025-03-14\nOperator,Lee\n\n"
    b"Time,Temperature,DO\nh,C,%\n0,30.5,55\n1,30.6,52\n2,30.4,50\n"
)
TIDY = profile(["Time (h)", "pH", "DO (%)"], [HOURS, value(), value()])
TIDY_FILE = b"Time (h),pH,DO (%)\n0,7.0,40\n1,7.1,38\n2,7.0,36\n3,6.9,35\n4,6.9,33\n"


def _fingerprint(data: bytes, layout: LayoutProfile) -> str:
    result = execute(data, layout, timezone=None)
    assert result["success"], result.get("error")
    return fingerprint_layout(result["metadata"]["layout_signature"])


def _known(key: str, example: bytes, layout: LayoutProfile) -> Known:
    return Known(key, layout, _fingerprint(example, layout))


def _delimited(data: bytes, *known: Known) -> Matches:
    draft = read_sheet(data)
    return match(data, known, draft=draft, proposal=propose_sheet(draft))


def _workbook(data: bytes, *known: Known) -> Matches:
    survey = survey_workbook(data)
    drafted = propose_workbook(data, survey, None, None)
    return match(data, known, survey=survey, draft=drafted.table, proposal=drafted.proposal)


def test_the_units_row_and_the_order_of_the_header_cells_are_in_the_fingerprint() -> None:
    other_units = FIRST.replace(b"h,C,%", b"h,K,%")
    swapped = FIRST.replace(b"Temperature,DO", b"DO,Temperature")
    swapped_layout = profile(
        ["Time", "DO", "Temperature"], [HOURS, value(), value()], units="row_below_header"
    )

    assert _fingerprint(other_units, UNITS_ROW) != _fingerprint(FIRST, UNITS_ROW)
    assert _fingerprint(swapped, swapped_layout) != _fingerprint(FIRST, UNITS_ROW)


def test_a_workbook_table_on_another_sheet_and_cell_shares_the_fingerprint() -> None:
    rows = [["Time (h)", "pH"], [0, 7.0], [1, 7.1]]
    first = workbook({"Run 1": Sheet(rows)})
    second = workbook({"Notes": Sheet([["notes"]]), "Run 2": Sheet(rows, top=3, left=2)})

    assert _fingerprint(
        first, sheet_profile(["Time (h)", "pH"], [HOURS, value()], sheet="Run 1")
    ) == (_fingerprint(second, sheet_profile(["Time (h)", "pH"], [HOURS, value()], sheet="Run 2")))


def test_a_file_of_a_reviewed_layout_matches_it_exactly() -> None:
    found = _delimited(SECOND, _known("units", FIRST, UNITS_ROW), _known("tidy", TIDY_FILE, TIDY))

    assert set(found.exact) == {"units"}
    assert found.partial == {}
    assert fingerprint_layout(found.exact["units"]) == _fingerprint(FIRST, UNITS_ROW)


@pytest.mark.parametrize(
    ("start", "units"),
    [(b"Time,Mean,Std\nh,g/L,g/L\n", ("h", "g/L", "g/L")), (b"Title,,\n,,\nTime,Mean,Std\n", None)],
)
def test_a_standard_deviation_column_does_not_identify_a_units_row(start, units):
    table = read_sheet(start + b"0,1,0.1\n1,2,0.3\n")
    assert table.header == ("Time", "Mean", "Std")
    assert table.units == units


def test_a_changed_elapsed_unit_is_proposed_only_for_a_new_revision() -> None:
    example = FIRST.replace(b"1,37.1", b"30,37.1")
    changed = example.replace(b"h,C,%", b"min,C,%")

    found = _delimited(changed, _known("units", example, UNITS_ROW))

    assert found.exact == {}
    candidate = found.partial["units"]
    assert candidate.new == ()
    assert candidate.layout is not None
    result = execute(changed, candidate.layout, timezone=None)
    assert [record["time_hours"] for record in result["raw_records"]] == [0, 0, 0.5, 0.5]
    assert execute(changed, UNITS_ROW, timezone=None)["error_code"] == "layout_unit_conflict"


def test_moved_clocks_use_their_own_units_and_keep_the_approved_scale_for_a_blank() -> None:
    headers = ["Offset", "pH", "Time", "DO"]
    reviewed = sheet_profile(
        headers,
        [HOURS, value(), {"role": "time", "time": DAYS}, value(2)],
        units="row_below_header",
    )
    example = one_sheet([headers, ["h", "pH", "d", "%"], [1, 7, 2, 50]])
    changed = one_sheet([["Time", "DO", "Offset", "pH"], [None, "%", "min", "pH"], [2, 50, 30, 7]])

    found = _workbook(changed, _known("clocks", example, reviewed))

    candidate = found.partial["clocks"].layout
    assert candidate is not None
    result = execute(changed, candidate, timezone=None)
    assert [record["time_hours"] for record in result["raw_records"]] == [48, 0.5]


@pytest.mark.parametrize("name", ["Time (h)", "Time (min)"])
def test_a_contradictory_units_row_does_not_replace_the_scale_in_the_header(name) -> None:
    reviewed = profile(["Time (h)", "pH"], [HOURS, value()], units="row_below_header")
    example = b"Time (h),pH\nh,pH\n1,7\n"
    unit = "min" if name == "Time (h)" else "h"
    changed = f"{name},pH\n{unit},pH\n30,7\n".encode()

    found = _delimited(changed, _known("units", example, reviewed))

    assert found.partial["units"].time_unit_changes == ()
    candidate = found.partial["units"].layout
    assert candidate is not None
    result = execute(changed, candidate, timezone=None)
    assert result["error_code"] == "layout_unit_conflict"
    assert result["error_context"]["declared_unit"] == "h"


def test_two_reviewed_layouts_that_read_a_file_exactly_are_both_reported() -> None:
    latin = profile(["Time (h)", "pH", "DO (%)"], [HOURS, value(), value()], encoding="latin-1")

    found = _delimited(
        TIDY_FILE, _known("utf-8", TIDY_FILE, TIDY), _known("latin", TIDY_FILE, latin)
    )

    assert set(found.exact) == {"utf-8", "latin"}


def test_a_file_another_delimiter_splits_matches_nothing() -> None:
    semicolons = TIDY_FILE.replace(b",", b";")

    found = _delimited(semicolons, _known("tidy", TIDY_FILE, TIDY))

    assert found == Matches()


def test_a_renamed_header_is_a_partial_match_whose_one_new_header_is_the_renamed_one() -> None:
    renamed = TIDY_FILE.replace(b"pH,", b"pH probe,")

    found = _delimited(renamed, _known("tidy", TIDY_FILE, TIDY))

    assert found.exact == {}
    adapted = found.partial["tidy"]
    assert (adapted.known, adapted.new, adapted.absent) == (
        ("Time (h)", "DO (%)"),
        ("pH probe",),
        ("pH",),
    )
    assert adapted.layout is not None
    assert execute(renamed, adapted.layout, timezone=None)["success"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Time (h)", "Time [min]"),
        ("Time", "Time (min)"),
        ("Hours", "Minutes"),
        ("Time h", "Time min"),
    ],
)
def test_a_changed_header_scale_can_be_approved_on_the_original_profile(old, new) -> None:
    layout = profile([old, "pH", "DO (%)"], [HOURS, value(), value()])
    example = TIDY_FILE.replace(b"Time (h)", old.encode())
    other = f"{new},pH,DO (%)\n0,7,40\n30,7.1,38\n60,7,38\n".encode()
    found = _delimited(other, _known("tidy", example, layout))
    assert found.exact == {}
    assert execute(other, layout, timezone=None)["error_code"] == "layout_unit_conflict"
    candidate = found.partial["tidy"]
    assert candidate.layout is not None
    assert candidate.time_unit_changes == (
        f"Table column 1 ({new}) uses minutes. The approved profile uses hours.",
    )
    result = execute(other, candidate.layout, timezone=None)
    assert [row["time_hours"] for row in result["raw_records"]] == [0, 0, 0.5, 0.5, 1, 1]


def test_a_file_that_holds_none_of_a_layouts_time_headers_matches_nothing() -> None:
    other = TIDY_FILE.replace(b"Time (h)", b"Elapsed (h)")

    assert _delimited(other, _known("tidy", TIDY_FILE, TIDY)) == Matches()


def test_a_workbook_table_on_a_sheet_of_another_name_is_a_partial_match_that_names_it() -> None:
    rows = [["Time (h)", "pH"], *([hour, 7.0] for hour in range(6))]
    reviewed = sheet_profile(["Time (h)", "pH"], [HOURS, value()], sheet="Run 1", units="none")
    example = workbook({"Run 1": Sheet(rows)})

    same = _workbook(workbook({"Run 1": Sheet(rows[:4])}), _known("run", example, reviewed))
    renamed = _workbook(workbook({"Run 2": Sheet(rows)}), _known("run", example, reviewed))

    assert set(same.exact) == {"run"}
    assert renamed.exact == {}
    adapted = renamed.partial["run"]
    assert (adapted.new, adapted.absent) == ((), ())
    assert adapted.layout is not None
    assert adapted.layout.container.model_dump()["sheet"] == "Run 2"


def test_a_two_row_header_split_at_another_row_matches_nothing_exactly() -> None:
    joined = ["Time (h)", "Temperature (C) / Channel (K) / Probe A", "DO (%) / Probe B"]
    reviewed = sheet_profile(
        joined, [HOURS, value(), value()], sheet="Data", header_rows=2, units="in_header"
    )
    readings = [[hour, 273.15 + hour, 40 + hour] for hour in range(4)]
    celsius = workbook(
        {
            "Data": Sheet(
                [
                    ["Time (h)", "Temperature (C)", "DO (%)"],
                    ["", "Channel (K) / Probe A", "Probe B"],
                    *readings,
                ]
            )
        }
    )
    kelvin = workbook(
        {
            "Data": Sheet(
                [
                    ["Time (h)", "Temperature (C) / Channel (K)", "DO (%)"],
                    ["", "Probe A", "Probe B"],
                    *readings,
                ]
            )
        }
    )
    survey = survey_workbook(kelvin)

    found = match(kelvin, [_known("celsius", celsius, reviewed)], survey=survey)

    assert [table.header for table in survey.sheets[0].candidates][0] == tuple(joined)
    assert found.exact == {}


@pytest.mark.parametrize(
    ("one", "two", "review"),
    [
        ("pH A", "pH B", False),
        ("pH A01", "pH B", True),
        ("pH A B", "pH B", True),
        ("pH (A)", "pH (B)", True),
        ("Left", "Right", True),
    ],
)
def test_a_series_is_reused_only_when_each_header_names_its_label_alone(one, two, review) -> None:
    layout = profile(["Time (h)", one, two], [HOURS, labelled("A"), labelled("B")], series="A")

    assert requires_series_review(layout) is review


def test_repeated_measurement_headers_need_their_own_assignments() -> None:
    clocks = profile(["Time (h)", "pH", "Time (h)", "DO"], [HOURS, value(), HOURS, value(2)])
    samples = profile(
        ["Sample", "Time (h)", "Concentration", "Concentration"],
        [SAMPLE_CODE, HOURS, analyte("glucose", "g/L"), analyte("lactate_conc", "g/L")],
        target="samples",
    )
    block = profile(
        ["Time (h)", "Temperature", "Note"],
        [HOURS, value(), {"role": "unread", "reason": "other"}],
        series="B",
        blocks={"read": [{"marker": "B", "header": ["Time (h)", "pH", "pH"]}]},
    )

    assert not requires_series_review(clocks)
    assert requires_series_review(samples)
    assert requires_series_review(block)


def test_only_the_checked_dasgip_layout_reuses_its_abbreviated_vessel_headers() -> None:
    checked = entry("dasgip-53-columns").profile.layout
    document = checked.model_dump(mode="json")
    columns = document["columns"]
    columns[2]["series"], columns[3]["series"] = "MUTs", "FLSCN8_AOX1"

    assert not requires_series_review(checked)
    assert requires_series_review(parse_profile(json.dumps(document)))


@pytest.mark.parametrize("xlsx", [False, True])
def test_only_another_turned_sheet_matches_a_saved_across_profile(xlsx):
    data = one_sheet([["Time (h)", 0, 1], ["pH", 7, 6]]) if xlsx else b"Time (h),0,1\npH,7,6"
    ordinary = one_sheet([["Time (h)", "pH"], [0, 7], [1, 6]]) if xlsx else b"Time (h),pH\n0,7\n1,6"
    draft = (
        propose_workbook(data, survey_workbook(data)).proposal
        if xlsx
        else propose_sheet(read_sheet(data))
    )
    layout = answer(draft, {draft.questions[0].id: "across"})
    known = _known("across", data, layout)
    matches = _workbook if xlsx else _delimited
    assert "across" in matches(data, known).exact
    assert matches(ordinary, known) == Matches()


@pytest.mark.parametrize("xlsx", [False, True])
def test_unnamed_layout_needs_fresh_assignments_even_for_the_same_width(xlsx):
    data = one_sheet([[0, 7], [1, 6]]) if xlsx else b"0,7\n1,6"
    other = one_sheet([[0, 48], [1, 43]]) if xlsx else b"0,48\n1,43"
    draft = (
        propose_workbook(data, survey_workbook(data)).proposal
        if xlsx
        else propose_sheet(read_sheet(data))
    )
    layout = answer(draft, {draft.questions[0].id: "0:h"})
    assert requires_series_review(layout)
    known = _known("unnamed", data, layout)
    matches = _workbook if xlsx else _delimited
    assert matches(other, known) == Matches()


@pytest.mark.parametrize("xlsx", [False, True])
@pytest.mark.parametrize(
    ("before", "after"),
    [
        (
            [["Time (h)", "DO"], [0, 45], [1, 43]],
            [["Time (h)", "DO"], [0, 45], [1, -999], [2, -999]],
        ),
        (
            [["Time (h)", "DO", "Status"], [0, 45, "Running"], [1, 43, "Stopped"]],
            [["Time (h)", "DO", "Status"], [0, 45, "Good"], [1, -999, "Bad"]],
        ),
    ],
)
def test_reviewed_layout_rechecks_quality_and_missing_codes(xlsx, before, after):
    def file(rows):
        return one_sheet(rows) if xlsx else "\n".join(",".join(map(str, r)) for r in rows).encode()

    data = file(before)
    draft = (
        propose_workbook(data, survey_workbook(data)).proposal
        if xlsx
        else propose_sheet(read_sheet(data))
    )
    layout = answer(draft, {q.id: "none" for q in draft.questions})
    known = _known("clean", data, layout)
    matches = _workbook if xlsx else _delimited
    assert "clean" in matches(data, known).exact
    assert matches(file(after), known) == Matches()


@pytest.mark.parametrize("xlsx", [False, True])
@pytest.mark.parametrize(
    ("label", "last"), [("Type", "QC"), ("Status", "failed"), ("Sample", "S9")]
)
def test_layout_detects_new_reference_or_repeated_sample_but_allows_renaming(xlsx, label, last):
    def table(first, second):
        rows = [["Time (h)", label, "pH"], [0, first, 7], [1, second, 6]]
        return one_sheet(rows) if xlsx else "\n".join(",".join(map(str, r)) for r in rows).encode()

    data = table("S1", "S2")
    draft = (
        propose_workbook(data, survey_workbook(data)).proposal
        if xlsx
        else propose_sheet(read_sheet(data))
    )
    layout = answer(draft, {q.id: "none" for q in draft.questions})
    known = _known("reviewed", data, layout)
    matches = _workbook if xlsx else _delimited
    assert "reviewed" in matches(table("S9", "S10"), known).exact
    assert matches(table("S9", last), known) == Matches()


def test_a_changed_unit_needs_review_but_new_metadata_can_match():
    data = b"Time (h),Glucose,Glucose unit,Operator,Batch,Lot\n0,2,g/L,A,B,C\n1,3,g/L,A,B,C"
    known = _known("run", data, answer(propose_sheet(read_sheet(data)), {}))
    assert "run" in _delimited(data.replace(b"A,B,C", b"D,E,F"), known).exact
    assert _delimited(data.replace(b"g/L", b"mg/L"), known) == Matches()


@pytest.mark.parametrize(
    "rows", [b"0,F1-0,1\n0,F2-0,2", b"0,S1,1\n0.0,S2,2", b"0,F1-0,1\n1,F2-0,2"]
)
def test_a_saved_one_run_default_rechecks_sample_names_and_times(rows):
    header = b"Time (h),Sample,OD600\n"
    data = header + b"0,S1,1\n1,S2,2"
    known = _known("run", data, answer(propose_sheet(read_sheet(data)), {}))
    assert _delimited(header + rows, known) == Matches()


def test_a_saved_feed_phase_does_not_cover_a_seed_stage():
    data = b"Time (h),Phase,pH\n0,Batch,6\n1,Feed,7"
    known = _known("run", data, answer(propose_sheet(read_sheet(data)), {}))
    assert "run" in _delimited(data, known).exact
    assert _delimited(data.replace(b"Batch", b"Seed"), known) == Matches()
