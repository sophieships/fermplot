"""A NucleoView NC-200 report reads one assay row per mapped result, or refuses the file."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.nucleoview import NucleoViewOptions, NucleoViewReader
from app.kernel.refusals import CodedError
from app.services.ingestion_failure_messages import safe_failure_message

ANALYSERS = Path(__file__).parent / "fixtures" / "analysers"
ANALYTES: dict[str, str | None] = {
    "Viability (%)": "viability_percent",
    "Live (cells/ml)": "viable_cell_density",
    "Dead (cells/ml)": "dead_cell_density",
    "Total (cells/ml)": "total_cell_density",
    "Estimated cell diameter (um)": "cell_diameter",
    "Estimated cell diameter [um]": "cell_diameter",
    "Cell diameter standard deviation (um)": "cell_diameter_sd",
    "(%) of cells in aggregates with five or more cells": "aggregated_percent",
}


def _example(n: int) -> bytes:
    return (ANALYSERS / f"chemometec_nucleoview_example0{n}.csv").read_bytes()


def _read(data: bytes, analytes: dict[str, str | None] = ANALYTES, timezone: str | None = None):
    options = NucleoViewOptions(reader="nucleoview", analytes=analytes)
    return NucleoViewReader.read(data, options.interpretation(timezone))


def _edited(line: int, text: str | None) -> bytes:
    lines = _example(1).split(b"\r\n")
    if text is None:
        del lines[line - 1]
    else:
        lines[line - 1] = text.encode()
    return b"\r\n".join(lines)


def _refusal(data: bytes, analytes: dict[str, str | None] = ANALYTES):
    with pytest.raises(CodedError) as caught:
        _read(data, analytes)
    return caught.value.code, caught.value.context


def test_a_report_reads_each_mapped_result_in_the_unit_its_key_states():
    read = _read(_example(1))

    assert [(row.row_number, row.analyte, row.value, row.unit) for row in read.rows] == [
        (4, "viability_percent", 68.2, "%"),
        (5, "viable_cell_density", 2_450_000.0, "cells/mL"),
        (6, "dead_cell_density", 1_140_000.0, "cells/mL"),
        (7, "total_cell_density", 3_580_000.0, "cells/mL"),
        (9, "cell_diameter", 9.1, "um"),
        (10, "cell_diameter_sd", 6.9, "um"),
        (11, "aggregated_percent", 3.0, "%"),
    ]
    assert {
        (row.sample_code, row.method, row.preparation, row.dilution_factor, row.quality)
        for row in read.rows
    } == {("20231120-0012-c-cellsABCD", None, None, 1.0, "good")}
    assert [row.source_field for row in read.rows][:2] == ["Viability (%)", "Live (cells/ml)"]


@pytest.mark.parametrize(
    ("n", "timezone", "measured"),
    [
        (1, None, datetime(2023, 11, 20, 14, 30, 16, tzinfo=UTC)),
        (1, "America/Denver", datetime(2023, 11, 20, 14, 30, 16, tzinfo=UTC)),
        (2, None, datetime(2023, 11, 20, 18, 3, 0, tzinfo=UTC)),
    ],
)
def test_no_row_states_a_sample_time_and_each_keeps_its_date_time_at_the_report_s_offset(
    n, timezone, measured
):
    read = _read(_example(n), timezone=timezone)

    assert {
        (row.sample_time_hours, row.sample_ts_utc, row.sample_ts_raw, row.measured_at)
        for row in read.rows
    } == {(None, None, None, measured)}


@pytest.mark.parametrize(
    ("n", "analytes", "code", "row", "column", "value"),
    [
        (4, ANALYTES, "value_not_numeric", 7, "Total (cells/ml)", "3.58E3 (Out of optimal range)"),
        (
            4,
            {**ANALYTES, "Total (cells/ml)": None},
            "value_not_numeric",
            9,
            "Estimated cell diameter [um]",
            "Not determined",
        ),
        (6, ANALYTES, "value_not_numeric", 9, "Estimated cell diameter (um)", "13.2 (Uncertain"),
        (
            6,
            {**ANALYTES, "Estimated cell diameter (um)": None},
            "report_key_unknown",
            10,
            "key",
            "determination)",
        ),
        (
            3,
            ANALYTES,
            "report_format_unknown",
            1,
            "line",
            "Viability and Cell Count Assay - example cell counting; ;,",
        ),
        (8, ANALYTES, "report_format_unknown", 1, "line", "Source ID:\t99999999-00009"),
    ],
    ids=[
        "out_of_range",
        "not_determined",
        "uncertain",
        "uncertain_set_aside",
        "comma_ends",
        "nc_202",
    ],
)
def test_an_example_the_reader_does_not_take_refuses_at_its_line(
    n, analytes, code, row, column, value
):
    refused, detail = _refusal(_example(n), analytes)

    assert (refused, detail["row"], detail["column"], detail["value"]) == (code, row, column, value)


def test_an_example_s_censored_diameter_reads_as_its_bound():
    read = _read(_example(5))

    assert [(row.row_number, row.analyte, row.value, row.censoring) for row in read.rows] == [
        (4, "viability_percent", 68.2, None),
        (5, "viable_cell_density", 2_450_000.0, None),
        (6, "dead_cell_density", 1_140_000.0, None),
        (7, "total_cell_density", 3_580_000.0, None),
        (9, "cell_diameter", 8.0, "left"),
        (10, "cell_diameter_sd", 6.9, None),
        (11, "aggregated_percent", 3.0, None),
    ]


@pytest.mark.parametrize(
    ("line", "text", "value", "censoring"),
    [
        (4, "Viability (%);≥99;", 99.0, "right"),
        (5, "Live (cells/ml);< 1.0E5;", 100_000.0, "left"),
        (7, "Total (cells/ml);  >  1E7 ;", 10_000_000.0, "right"),
        (11, "(%) of cells in aggregates with five or more cells;≤1;", 1.0, "left"),
    ],
)
def test_a_leading_sign_makes_the_result_a_bound(line, text, value, censoring):
    read = _read(_edited(line, text))

    assert [(row.row_number, row.value, row.censoring) for row in read.rows if row.censoring] == [
        (line, value, censoring)
    ]
    assert len(read.rows) == 7


@pytest.mark.parametrize(
    ("line", "text", "code"),
    [
        (5, "Live (cells/ml);<abc;", "value_not_numeric"),
        (5, "Live (cells/ml);<<1E5;", "value_not_numeric"),
        (5, "Live (cells/ml);<=1E5;", "value_not_numeric"),
        (5, "Live (cells/ml);~1E5;", "value_not_numeric"),
        (5, "Live (cells/ml);<;", "value_not_numeric"),
        (5, "Live (cells/ml);> inf;", "non_finite_value"),
        (12, "Sample Volume (ul);<200.0;", "value_not_numeric"),
        (14, "Multiplication factor;>1.000;", "value_not_numeric"),
    ],
)
def test_a_sign_before_anything_but_a_number_or_on_a_setting_refuses_at_its_line(line, text, code):
    key, value, _ = text.split(";")

    refused, detail = _refusal(_edited(line, text))

    assert (refused, detail["row"], detail["column"], detail["value"]) == (code, line, key, value)


NOT_UTF8 = _example(1).replace(b"DrScientist", b"Dr\xe9", 1)
REFUSALS = [
    (
        _edited(5, "Live (cells/ml);10.00%;"),
        "value_not_numeric",
        {"row": 5, "column": "Live (cells/ml)", "value": "10.00%"},
        "Row 5, column 'Live (cells/ml)': '10.00%' is not a number.",
    ),
    (
        _edited(5, "Live (cells/ml);2.45;E6"),
        "report_line_invalid",
        {"row": 5, "column": "line", "value": "Live (cells/ml);2.45;E6"},
        "Row 5, column 'line': 'Live (cells/ml);2.45;E6' is not a key and a value split by ';'.",
    ),
    (
        _edited(45, "csv file version;3"),
        "report_format_unknown",
        {"row": 45, "column": "csv file version", "value": "3", "expected": "2"},
        (
            "Row 45, column 'csv file version': '3' is not '2', so the file is not a NucleoView "
            "report this reader supports."
        ),
    ),
    (
        _edited(45, None),
        "report_format_unknown",
        {"key": "csv file version", "format": "NucleoView"},
        (
            "The file has no 'csv file version' line, so it is not a NucleoView report this "
            "reader supports."
        ),
    ),
    (
        _edited(36, "Instrument type;NucleoView NC-202"),
        "report_format_unknown",
        {"row": 36, "column": "Instrument type", "value": "NucleoView NC-202"},
        (
            "Row 36, column 'Instrument type': 'NucleoView NC-202' is not 'NucleoView NC-200', "
            "so the file is not a NucleoView report this reader supports."
        ),
    ),
    (
        _edited(2, None),
        "report_key_missing",
        {"key": "Image", "format": "NucleoView"},
        "The file has no 'Image' line, so it names no sample.",
    ),
    (
        _edited(39, None),
        "report_key_missing",
        {"key": "Time zone offset", "format": "NucleoView"},
        "The file has no 'Time zone offset' line, so it states no measurement time.",
    ),
    (
        _edited(39, "Time zone offset;5.5"),
        "report_value_unexpected",
        {"row": 39, "column": "Time zone offset", "value": "5.5"},
        (
            "Row 39, column 'Time zone offset': '5.5' is not a whole number of hours from UTC, "
            "at most 14 either way."
        ),
    ),
    (
        _edited(39, "Time zone offset;15"),
        "report_value_unexpected",
        {"row": 39, "column": "Time zone offset", "value": "15"},
        (
            "Row 39, column 'Time zone offset': '15' is not a whole number of hours from UTC, "
            "at most 14 either way."
        ),
    ),
    (
        _edited(14, "Multiplication factor;-1"),
        "report_value_unexpected",
        {"row": 14, "column": "Multiplication factor", "value": "-1"},
        "Row 14, column 'Multiplication factor': '-1' is not a dilution factor above 0.",
    ),
    (
        _edited(12, "Sample Volume (ul);200 ul"),
        "value_not_numeric",
        {"row": 12, "column": "Sample Volume (ul)", "value": "200 ul"},
        "Row 12, column 'Sample Volume (ul)': '200 ul' is not a number.",
    ),
    (
        _edited(47, "//[ECEC5A4]"),
        "report_line_invalid",
        {"row": 47, "column": "line", "value": "//[ECEC5A4]"},
        "Row 47, column 'line': '//[ECEC5A4]' is not a key and a value split by ';'.",
    ),
    (
        _edited(20, "//[ECEC5A41]"),
        "report_line_invalid",
        {"row": 20, "column": "line", "value": "//[ECEC5A41]"},
        "Row 20, column 'line': '//[ECEC5A41]' is not a key and a value split by ';'.",
    ),
    (
        NOT_UTF8,
        "csv_parse_invalid",
        {"failure": "decode", "encoding": "utf-8", "offset": NOT_UTF8.index(b"\xe9")},
        f"The file does not decode as utf-8 at byte {NOT_UTF8.index(b'\xe9')}.",
    ),
]


@pytest.mark.parametrize(
    ("data", "code", "context", "message"),
    REFUSALS,
    ids=[
        "value_not_numeric:5",
        "report_line_invalid:5",
        "report_format_unknown:45",
        "report_format_unknown:csv file version",
        "report_format_unknown:36",
        "report_key_missing:Image",
        "report_key_missing:Time zone offset",
        "report_value_unexpected:39:fractional",
        "report_value_unexpected:39:out-of-range",
        "report_value_unexpected:14",
        "value_not_numeric:12",
        "report_line_invalid:47",
        "report_line_invalid:20",
        "csv_parse_invalid:decode",
    ],
)
def test_a_report_that_breaks_a_rule_is_refused_naming_the_line(data, code, context, message):
    refused, detail = _refusal(data)

    assert refused == code
    assert {key: detail[key] for key in context} == context
    assert safe_failure_message(refused, detail) == message


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        ("Date time;2023-11-20 16:30:16", "is not a time written as 'yyyymmdd hhmmss'"),
        ("Date time;20231131 163016", "is not a calendar date and time"),
    ],
    ids=["iso", "november_31"],
)
def test_a_date_time_not_in_the_report_s_own_writing_refuses(text, rule):
    refused, detail = _refusal(_edited(38, text))

    assert (refused, detail["row"], detail["column"], detail["rule"]) == (
        "timestamp_format_invalid",
        38,
        "Date time",
        rule,
    )


def test_a_report_of_another_format_version_refuses_before_any_value_is_read():
    data = _edited(45, "csv file version;3").replace(
        b"Live (cells/ml);2.45E6;", b"Live (cells/ml);2,45 M;"
    )

    refused, detail = _refusal(data)

    assert (refused, detail["row"], detail["column"]) == (
        "report_format_unknown",
        45,
        "csv file version",
    )


def test_an_analyte_map_naming_a_key_the_format_has_no_result_for_does_not_validate():
    with pytest.raises(ValidationError, match="not results of a NucleoView report"):
        NucleoViewOptions(reader="nucleoview", analytes={"Live (cells/mL)": "viable_cell_density"})
