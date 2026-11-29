"""A Vi-CELL XR report reads one assay row per mapped result, or refuses the file."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.cedex_bio_ht import CedexBioHtOptions
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.vi_cell_xr import ViCellXrOptions, ViCellXrReader
from app.kernel.refusals import CodedError
from app.services.ingestion_failure_messages import safe_failure_message

ANALYSERS = Path(__file__).parent / "fixtures" / "analysers"
EXAMPLE07 = "Beckman_Vi-Cell-XR_example07_instrumentOutput.txt"
EXAMPLE08 = "Beckman_Vi-Cell-XR_example08_instrumentOutput.txt"
UNREAD = (
    "Images",
    "Saved images",
    "Total cells",
    "Viable cells",
    "Nonviable cells",
    "Average circularity",
    "Average cells / image",
    "Total diameter sum",
    "Total circularity sum",
    "Background intensity sum",
)
ANALYTES: dict[str, str | None] = {
    **dict.fromkeys(UNREAD),
    "Viability (%)": "viability_percent",
    "Total cells / ml (x 10^6)": "total_cell_density",
    "Total viable cells / ml (x 10^6)": "viable_cell_density",
    "Average diameter (microns)": "cell_diameter",
}


def _read(data: bytes, analytes: dict[str, str | None] = ANALYTES, timezone: str | None = "UTC"):
    options = ViCellXrOptions(reader="vi_cell_xr", analytes=analytes)
    return ViCellXrReader.read(data, options.interpretation(timezone))


def _bytes(name: str = EXAMPLE07) -> bytes:
    return (ANALYSERS / name).read_bytes()


def _edited(line: int, text: str | None) -> bytes:
    lines = _bytes().split(b"\r\n")
    if text is None:
        del lines[line - 1]
    else:
        lines[line - 1] = text.encode()
    return b"\r\n".join(lines)


def _refusal(data: bytes, analytes: dict[str, str | None] = ANALYTES, timezone: str | None = "UTC"):
    with pytest.raises(CodedError) as caught:
        _read(data, analytes, timezone)
    return caught.value.code, caught.value.context


def test_a_report_reads_each_mapped_result_in_the_unit_its_key_states():
    read = _read(_bytes())

    assert [
        (row.row_number, row.sample_code, row.analyte, row.value, row.unit, row.source_field)
        for row in read.rows
    ] == [
        (19, "CLB001", "viability_percent", 97.0, "%", "Viability (%)"),
        (20, "CLB001", "total_cell_density", 90.2, "10^6 cells/mL", "Total cells / ml (x 10^6)"),
        (
            21,
            "CLB001",
            "viable_cell_density",
            87.4,
            "10^6 cells/mL",
            "Total viable cells / ml (x 10^6)",
        ),
        (22, "CLB001", "cell_diameter", 17.3, "um", "Average diameter (microns)"),
    ]
    assert {
        (row.method, row.preparation, row.dilution_factor, row.quality) for row in read.rows
    } == {(None, None, 20.0, "good")}
    assert read.columns[:3] == ("Sample ID", "File name", "Time")


def test_a_result_mapped_to_null_is_set_aside():
    read = _read(_bytes(EXAMPLE08), {**ANALYTES, "Total cells / ml (x 10^6)": None})

    assert [(row.row_number, row.analyte, row.value) for row in read.rows] == [
        (19, "viability_percent", 85.1),
        (21, "viable_cell_density", 19.3),
        (22, "cell_diameter", 15.5),
    ]
    assert {(row.sample_code, row.dilution_factor) for row in read.rows} == {("CL001", 10.0)}


@pytest.mark.parametrize(
    ("name", "timezone", "measured"),
    [
        (EXAMPLE07, "Europe/Berlin", datetime(2023, 9, 29, 3, 21, 32, tzinfo=UTC)),
        (EXAMPLE07, "America/New_York", datetime(2023, 9, 29, 9, 21, 32, tzinfo=UTC)),
        (EXAMPLE08, "Europe/Berlin", datetime(2024, 5, 18, 11, 10, 16, tzinfo=UTC)),
    ],
)
def test_no_row_states_a_sample_time_and_each_keeps_its_run_date_in_the_declared_zone(
    name, timezone, measured
):
    read = _read(_bytes(name), timezone=timezone)

    assert {
        (row.sample_time_hours, row.sample_ts_utc, row.sample_ts_raw, row.measured_at)
        for row in read.rows
    } == {(None, None, None, measured)}


REFUSALS = [
    (
        _edited(1, "Vi-CELL XR 2.07.1"),
        "report_format_unknown",
        {"row": 1, "column": "line", "value": "Vi-CELL XR 2.07.1"},
        (
            "Row 1, column 'line': 'Vi-CELL XR 2.07.1' is not 'Vi-CELL XR 2.06.3', so the file "
            "is not a Vi-CELL XR report this reader supports."
        ),
    ),
    (
        _edited(22, None) + b"\r\nResults:\r\nAverage diameter (microns) : 99.9",
        "report_line_invalid",
        {"row": 67, "column": "line", "value": "Results:"},
        (
            "Row 67, column 'line': 'Results:' is not a heading in the order 'Results:' then "
            "'Settings:', each once."
        ),
    ),
    (
        _edited(13, "Settings:"),
        "report_line_invalid",
        {"row": 13, "column": "line", "value": "Settings:"},
        (
            "Row 13, column 'line': 'Settings:' is not a heading in the order 'Results:' then "
            "'Settings:', each once."
        ),
    ),
    (
        _edited(16, "Total cells: 4263"),
        "report_line_invalid",
        {"row": 16, "column": "line", "value": "Total cells: 4263"},
        "Row 16, column 'line': 'Total cells: 4263' is not a key and a value split by ' : '.",
    ),
    (
        _edited(23, "Average roundness : 0.861"),
        "report_key_unknown",
        {"row": 23, "column": "key", "value": "Average roundness"},
        "Row 23, column 'key': 'Average roundness' is not a key the Vi-CELL XR reader knows.",
    ),
    (
        _edited(30, "Sample ID : CLB002"),
        "report_key_repeated",
        {"row": 30, "column": "key", "value": "Sample ID", "first_row": 3},
        "Row 30, column 'key': 'Sample ID' repeats the key of row 3.",
    ),
    (
        _edited(21, "Total viable cells / ml (x 10^6) : 10.00%"),
        "value_not_numeric",
        {"row": 21, "column": "Total viable cells / ml (x 10^6)", "value": "10.00%"},
        "Row 21, column 'Total viable cells / ml (x 10^6)': '10.00%' is not a number.",
    ),
    (
        _edited(21, "Total viable cells / ml (x 10^6) : 87.4 x10^6 cells/ml"),
        "value_not_numeric",
        {"row": 21, "value": "87.4 x10^6 cells/ml"},
        "Row 21, column 'Total viable cells / ml (x 10^6)': '87.4 x10^6 cells/ml' is not a number.",
    ),
    (
        _edited(19, "Viability (%) :"),
        "value_not_numeric",
        {"row": 19, "column": "Viability (%)", "value": ""},
        "Row 19, column 'Viability (%)': '' is not a number.",
    ),
    (
        _edited(22, "Average diameter (microns) : inf"),
        "non_finite_value",
        {"row": 22, "column": "Average diameter (microns)", "value": "inf"},
        "Row 22, column 'Average diameter (microns)': 'inf' is not a finite number.",
    ),
    (
        _edited(45, "Microns/pixel ratio : 0,6889"),
        "value_not_numeric",
        {"row": 45, "column": "Microns/pixel ratio", "value": "0,6889"},
        "Row 45, column 'Microns/pixel ratio': '0,6889' is not a number.",
    ),
    (
        _edited(5, "Time : 5:21:32 AM"),
        "report_value_unexpected",
        {"row": 5, "column": "Time", "value": "5:21:32 AM"},
        "Row 5, column 'Time': '5:21:32 AM' is not blank, and the reader reads nothing there.",
    ),
    (
        _edited(38, "Dilution : 0"),
        "report_value_unexpected",
        {"row": 38, "column": "Dilution", "value": "0"},
        "Row 38, column 'Dilution': '0' is not a dilution factor above 0.",
    ),
    (
        _edited(3, None),
        "report_key_missing",
        {"key": "Sample ID", "format": "Vi-CELL XR"},
        "The file has no 'Sample ID' line, so it names no sample.",
    ),
    (
        _edited(7, None),
        "report_key_missing",
        {"key": "RunDate", "format": "Vi-CELL XR"},
        "The file has no 'RunDate' line, so it states no measurement time.",
    ),
    (
        _edited(3, "Sample ID :  "),
        "layout_sample_code_missing",
        {"row": 3, "column": "Sample ID"},
        "Row 3, column 'Sample ID' has no sample code.",
    ),
    (
        _edited(3, "Sample ID : " + "S" * 101),
        "layout_bound_exceeded",
        {"row": 3, "bound": "sample_code_chars", "limit": 100, "found": 101},
        f"Row 3, column 'Sample ID': '{'S' * 60}…' is longer than 100 characters.",
    ),
    (
        _edited(3, "Sample ID : CLB\x00001"),
        "csv_parse_invalid",
        {"failure": "nul_character", "row": 3},
        "Row 3, cell 1 holds a NUL character.",
    ),
]


@pytest.mark.parametrize(
    ("data", "code", "context", "message"),
    REFUSALS,
    ids=[
        "report_format_unknown:1",
        "report_line_invalid:67",
        "report_line_invalid:13",
        "report_line_invalid:16",
        "report_key_unknown:23",
        "report_key_repeated:30",
        "value_not_numeric:21:percent",
        "value_not_numeric:21:with-units",
        "value_not_numeric:19",
        "non_finite_value:22",
        "value_not_numeric:45",
        "report_value_unexpected:5",
        "report_value_unexpected:38",
        "report_key_missing:Sample ID",
        "report_key_missing:RunDate",
        "layout_sample_code_missing:3",
        "layout_bound_exceeded:3",
        "csv_parse_invalid:3",
    ],
)
def test_a_report_that_breaks_a_rule_is_refused_naming_the_line(data, code, context, message):
    refused, detail = _refusal(data)

    assert refused == code
    assert {key: detail[key] for key in context} == context
    assert safe_failure_message(refused, detail) == message


@pytest.mark.parametrize(
    ("line", "text", "value", "censoring"),
    [
        (19, "Viability (%) : > 99.5", 99.5, "right"),
        (20, "Total cells / ml (x 10^6) : ≥1.2E2", 120.0, "right"),
        (21, "Total viable cells / ml (x 10^6) : <0.05", 0.05, "left"),
        (22, "Average diameter (microns) :   ≤  6 ", 6.0, "left"),
    ],
)
def test_a_leading_sign_makes_the_result_a_bound(line, text, value, censoring):
    read = _read(_edited(line, text))

    assert [(row.row_number, row.value, row.censoring) for row in read.rows if row.censoring] == [
        (line, value, censoring)
    ]
    assert len(read.rows) == 4


@pytest.mark.parametrize(
    ("line", "text", "code"),
    [
        (21, "Total viable cells / ml (x 10^6) : <abc", "value_not_numeric"),
        (21, "Total viable cells / ml (x 10^6) : <<1", "value_not_numeric"),
        (21, "Total viable cells / ml (x 10^6) : <=5", "value_not_numeric"),
        (21, "Total viable cells / ml (x 10^6) : ~5", "value_not_numeric"),
        (21, "Total viable cells / ml (x 10^6) : <", "value_not_numeric"),
        (21, "Total viable cells / ml (x 10^6) : > inf", "non_finite_value"),
        (38, "Dilution : <20.00", "value_not_numeric"),
        (45, "Microns/pixel ratio : >0.6889", "value_not_numeric"),
    ],
)
def test_a_sign_before_anything_but_a_number_or_on_a_setting_refuses_at_its_line(line, text, code):
    key, value = text.split(" : ")

    refused, detail = _refusal(_edited(line, text))

    assert (refused, detail["row"], detail["column"], detail["value"]) == (code, line, key, value)


@pytest.mark.parametrize(
    ("analytes", "code", "row"),
    [
        (
            {key: value for key, value in ANALYTES.items() if key != "Images"},
            "report_result_unmapped",
            14,
        ),
        ({**ANALYTES, "Total cells": "total_cells"}, "report_unit_missing", 16),
    ],
    ids=["unmapped", "no_unit"],
)
def test_a_result_the_map_cannot_read_refuses_at_its_key(analytes, code, row):
    refused, detail = _refusal(_bytes(), analytes)

    assert (refused, detail["row"], detail["column"]) == (code, row, "key")
    assert safe_failure_message(refused, detail).startswith(f"Row {row}, column 'key': ")


@pytest.mark.parametrize(
    ("line", "text", "rule"),
    [
        (7, "RunDate : 2023-09-29 05:21:32", "is not a time written as '29 Sep 2023  5:21:32 AM'"),
        (
            6,
            "LogDate : 29 Sep 2023 13:21:06 PM",
            "is not a time written as '29 Sep 2023  5:21:32 AM'",
        ),
        (8, "FileDate : 30 Feb 2023  5:23:31 AM", "is not a calendar date and time"),
    ],
    ids=["iso", "hour_13", "february_30"],
)
def test_a_time_not_in_the_report_s_own_writing_refuses(line, text, rule):
    refused, detail = _refusal(_edited(line, text))

    assert (refused, detail["row"], detail["column"], detail["rule"]) == (
        "timestamp_format_invalid",
        line,
        text.split(" : ")[0],
        rule,
    )


@pytest.mark.parametrize(
    ("text", "timezone", "code"),
    [
        ("RunDate : 29 Sep 2023  5:21:32 AM", None, "timestamp_timezone_required"),
        ("RunDate : 31 Mar 2024  2:30:00 AM", "Europe/Berlin", "timestamp_nonexistent_local_time"),
        ("RunDate : 27 Oct 2024  2:30:00 AM", "Europe/Berlin", "timestamp_ambiguous_local_time"),
    ],
    ids=["no_zone", "dst_gap", "dst_fold"],
)
def test_a_run_date_the_declared_zone_cannot_place_refuses(text, timezone, code):
    refused, detail = _refusal(_edited(7, text), timezone=timezone)

    assert (refused, detail["row"], detail["column"]) == (code, 7, "RunDate")


def test_an_analyte_map_naming_a_key_the_format_has_no_result_for_does_not_validate():
    with pytest.raises(ValidationError, match="not results of a Vi-CELL XR report"):
        ViCellXrOptions(reader="vi_cell_xr", analytes={"Sample ID": "viable_cell_density"})


def test_a_stored_interpretation_this_reader_does_not_reproduce_is_unsupported():
    interpretation = ViCellXrOptions(reader="vi_cell_xr", analytes=ANALYTES).interpretation("UTC")
    other = CedexBioHtOptions(reader="cedex_bio_ht", analytes={"ODB": "od_600"})

    for stale in (
        replace(interpretation, options='{"reader": "vi_cell_xr"}'),
        other.interpretation("UTC"),
    ):
        with pytest.raises(LayoutRefusal) as caught:
            ViCellXrReader.read(_bytes(), stale)
        assert caught.value.code == "source_interpretation_unsupported"
