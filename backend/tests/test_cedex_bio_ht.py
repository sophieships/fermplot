"""A Cedex Bio HT export reads one assay row per mapped result, or refuses the file."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.core.cedex_bio_ht import CedexBioHtOptions, CedexBioHtReader
from app.core.layout_profile.refusal import LayoutRefusal
from app.kernel.refusals import CodedError
from app.services.ingestion_failure_messages import safe_failure_message

ANALYSERS = Path(__file__).parent / "fixtures" / "analysers"
V5 = "roche_cedex_bioht_v5_example01.txt"
V6 = "roche_cedex_bioht_example04.txt"
V7 = "roche_cedex_bioht_v7_example_01.txt"
V7_DILUTION = "roche_cedex_bioht_v7_dilution_and_replicates.txt"
V6_MAP = {"ODB": "od_600", "GLC3B": "glucose", "AC2B": "acetate_conc"}
V5_TESTS = (
    "GLN2B AC2B IGGHD LDH2D NH3B FE2D TP2B LAC2B GLYD CA2B MG2B KB NAB ASPB GLYB ASNLB "
    "GLC3B GLU2B LDH2B PHO2B"
).split()
V7_READ = "GLN2B ASPB GLC3B GLU2B LAC2B LDH2D NAB NH3B PHO2B PYRB KB FE2D GLYB CA2B MG2B LDH2B"
V7_CENSORED = ("AC2B", "IGGHB", "TP2B", "ASNLB")


def _read(data: bytes, analytes: dict[str, str | None], timezone: str | None = "UTC"):
    options = CedexBioHtOptions(reader="cedex_bio_ht", analytes=analytes)
    return CedexBioHtReader.read(data, options.interpretation(timezone))


def _bytes(name: str) -> bytes:
    return (ANALYSERS / name).read_bytes()


def _edited(name: str, line: int, position: int, text: str) -> bytes:
    lines = _bytes(name).split(b"\n")
    cells = lines[line - 1].split(b"\t")
    cells[position] = text.encode()
    lines[line - 1] = b"\t".join(cells)
    return b"\n".join(lines)


def _refusal(data: bytes, analytes: dict[str, str | None], timezone: str | None = "UTC"):
    with pytest.raises(CodedError) as caught:
        _read(data, analytes, timezone)
    return caught.value.code, caught.value.context


def _summary(rows):
    return [
        (row.row_number, row.sample_code, row.method, row.analyte, row.value, row.unit)
        for row in rows
    ]


def test_a_v6_export_reads_every_result_with_its_test_code_and_field_6():
    read = _read(_bytes(V6), V6_MAP, "Europe/Berlin")

    assert _summary(read.rows) == [
        (2, "Plate1_1", "ODB", "od_600", 3.6227, "OD"),
        (3, "Plate1_1", "GLC3B", "glucose", 75.45, "mmol/L"),
        (4, "Plate1_1", "AC2B", "acetate_conc", 4.72, "mmol/L"),
        (5, "Plate1_2", "ODB", "od_600", 3.7082, "OD"),
        (6, "Plate1_2", "GLC3B", "glucose", 78.40, "mmol/L"),
        (7, "Plate1_2", "AC2B", "acetate_conc", 4.88, "mmol/L"),
        (8, "Plate1_3", "ODB", "od_600", 3.6555, "OD"),
        (9, "Plate1_3", "GLC3B", "glucose", 79.53, "mmol/L"),
        (10, "Plate1_3", "AC2B", "acetate_conc", 4.90, "mmol/L"),
    ]
    assert {(row.preparation, row.dilution_factor, row.quality) for row in read.rows} == {
        ("1/4", None, "good")
    }
    assert {row.source_field for row in read.rows} == {"result"}


def test_no_row_states_a_sample_time_and_each_keeps_its_measurement_in_the_declared_zone():
    read = _read(_bytes(V6), V6_MAP, "Europe/Berlin")

    assert {
        (row.sample_time_hours, row.sample_ts_utc, row.sample_ts_raw, row.timestamp_timezone)
        for row in read.rows
    } == {(None, None, None, None)}
    assert [(row.row_number, row.measured_at) for row in read.rows] == [
        (2, datetime(2022, 10, 20, 7, 44, 5, tzinfo=UTC)),
        (3, datetime(2022, 10, 20, 7, 44, 8, tzinfo=UTC)),
        (4, datetime(2022, 10, 20, 7, 45, 25, tzinfo=UTC)),
        (5, datetime(2022, 10, 20, 7, 45, 33, tzinfo=UTC)),
        (6, datetime(2022, 10, 20, 7, 45, 44, tzinfo=UTC)),
        (7, datetime(2022, 10, 20, 7, 45, 55, tzinfo=UTC)),
        (8, datetime(2022, 10, 20, 7, 46, 5, tzinfo=UTC)),
        (9, datetime(2022, 10, 20, 7, 46, 16, tzinfo=UTC)),
        (10, datetime(2022, 10, 20, 7, 46, 27, tzinfo=UTC)),
    ]


def test_a_v5_export_reads_its_own_field_order():
    analytes: dict[str, str | None] = {code: code.lower() for code in V5_TESTS}

    read = _read(_bytes(V5), {**analytes, "PYRB": None})

    assert _summary(read.rows)[:14] == [
        (2, "SAMPLE_01", "GLN2B", "gln2b", 5.393, "mmol/L"),
        (3, "SAMPLE_01", "AC2B", "ac2b", 797.17, "mg/L"),
        (4, "SAMPLE_01", "IGGHD", "igghd", 1637.0, "mg/L"),
        (5, "SAMPLE_01", "LDH2D", "ldh2d", 4588.56, "U/L"),
        (7, "SAMPLE_01", "NH3B", "nh3b", 153.453, "mg/L"),
        (8, "SAMPLE_01", "FE2D", "fe2d", 36.180, "mg/L"),
        (9, "SAMPLE_01", "TP2B", "tp2b", 5.51, "g/L"),
        (10, "SAMPLE_01", "LAC2B", "lac2b", 1.107, "g/L"),
        (11, "SAMPLE_01", "GLYD", "glyd", 1921.22, "mg/L"),
        (12, "SAMPLE_01", "CA2B", "ca2b", 24.27, "mg/L"),
        (13, "SAMPLE_01", "MG2B", "mg2b", 29.33, "mg/L"),
        (14, "SAMPLE_01", "KB", "kb", 16.44, "mmol/L"),
        (15, "SAMPLE_01", "NAB", "nab", 120.0, "mmol/L"),
        (16, "SAMPLE_01", "ASPB", "aspb", 1.169, "g/L"),
    ]
    assert len(read.rows) == 168 - 8
    assert {row.sample_code for row in read.rows} == {f"SAMPLE_0{n}" for n in range(1, 9)}
    assert read.rows[0].measured_at == datetime(2025, 4, 11, 8, 48, 23, tzinfo=UTC)
    assert (read.rows[9].quality, read.rows[9].deviation_note) == (
        "suspect",
        "Cedex Bio HT flag 'c'",
    )


def test_a_v7_export_reads_the_results_its_map_does_not_set_aside():
    analytes: dict[str, str | None] = {code: code.lower() for code in V7_READ.split()}

    read = _read(_bytes(V7), {**analytes, **dict.fromkeys(V7_CENSORED)})

    assert [(row.row_number, row.sample_code, row.value, row.unit) for row in read.rows] == [
        (2, "SAMPLE1", 0.241, "mmol/L"),
        (4, "SAMPLE3", 0.434, "g/L"),
        (5, "SAMPLE4", 3.303, "g/L"),
        (6, "SAMPLE5", 3.37, "mmol/L"),
        (8, "SAMPLE7", 1.014, "g/L"),
        (9, "SAMPLE8", 2739.13, "U/L"),
        (10, "SAMPLE9", 104.3, "mmol/L"),
        (11, "SAMPLE10", 136.229, "mg/L"),
        (12, "SAMPLE11", 662.70, "mg/L"),
        (13, "SAMPLE12", 29.335, "mg/L"),
        (14, "SAMPLE13", 10.62, "mmol/L"),
        (15, "SAMPLE14", 85.48, "mg/L"),
        (17, "SAMPLE16", 28.70, "mg/L"),
        (18, "SAMPLE17", 13.19, "mg/L"),
        (19, "SAMPLE18", 31.37, "mg/L"),
        (21, "SAMPLE20", 2812.19, "U/L"),
    ]
    assert [row.row_number for row in read.rows if row.quality == "suspect"] == [21]
    assert read.rows[-1].deviation_note == "Cedex Bio HT flag 'v'"
    assert {row.preparation for row in read.rows} == {None}


def test_a_v7_dilution_reads_as_its_factor():
    unread = dict.fromkeys(["LDH2D", "GLC3D", "ASNHD", "ASPD", "LAC2D"])

    read = _read(_bytes(V7_DILUTION), {"IGGHD": "igg", **unread})

    assert [
        (row.row_number, row.sample_code, row.value, row.dilution_factor, row.quality)
        for row in read.rows
    ] == [
        (2, "10AMB26002BR01", 3.933, None, "good"),
        (3, "10AMB26002BR01", 6.174, 5.0, "suspect"),
        (6, "11AMB26001NBR04", 7.549, None, "suspect"),
        (8, "11AMB26001NBR04", 6.670, 10.0, "suspect"),
        (10, "11AMB26001NBR04", 9.051, 2.0, "suspect"),
        (15, "7MCC25039NTK151", 4.569, None, "good"),
    ]
    assert read.rows[2].measured_at == datetime(2026, 2, 16, 9, 59, 54, tzinfo=UTC)


NOT_UTF8 = _bytes(V6).replace(b"Plate1_2", b"Plate1_\xe9", 1)
REFUSALS = [
    (
        b"sample_code,analyte,value,unit\nS1,glucose,1,g/L\n",
        "bio_ht_title_invalid",
        {"row": 1, "column": "row type", "value": "sample_code,analyte,value,unit"},
        (
            "Row 1, column 'row type': 'sample_code,analyte,value,unit' is not '0', so the file "
            "is not a Cedex Bio HT export."
        ),
    ),
    (
        _edited(V6, 1, 8, "6.0.0.1906 (1906)"),
        "bio_ht_version_unsupported",
        {"row": 1, "column": "software version", "value": "6.0.0.1906 (1906)"},
        (
            "Row 1, column 'software version': software version '6.0.0.1906 (1906)' is not one "
            "the reader supports ('5.0.0.1206 (1206.0)', '6.0.0.1905 (1905)', '7.0.0.2410 (2410)')."
        ),
    ),
    (
        _edited(V6, 5, 0, "41"),
        "bio_ht_code_unknown",
        {"row": 5, "column": "row type", "value": "41"},
        "Row 5, column 'row type': '41' is not a code the Cedex Bio HT reader knows.",
    ),
    (
        _edited(V6, 3, 4, "QC"),
        "bio_ht_code_unknown",
        {"row": 3, "column": "sample role", "value": "QC"},
        "Row 3, column 'sample role': 'QC' is not a code the Cedex Bio HT reader knows.",
    ),
    (
        _edited(V6, 3, 9, "h"),
        "bio_ht_code_unknown",
        {"row": 3, "column": "flag", "value": "h"},
        "Row 3, column 'flag': 'h' is not a code the Cedex Bio HT reader knows.",
    ),
    (
        _edited(V6, 4, 6, "LAC2B"),
        "bio_ht_analyte_unmapped",
        {"row": 4, "column": "test code", "value": "LAC2B"},
        "Row 4, column 'test code': test code 'LAC2B' is not in the reader's analyte map.",
    ),
    (
        _edited(V6, 2, 8, " "),
        "bio_ht_unit_missing",
        {"row": 2, "column": "unit"},
        "Row 2, column 'unit' has no unit, and the reader assumes none.",
    ),
    (
        _edited(V6, 2, 10, "  n/a"),
        "value_not_numeric",
        {"row": 2, "column": "result", "value": "  n/a"},
        "Row 2, column 'result': '  n/a' is not a number.",
    ),
    (
        _edited(V6, 2, 5, "1:4"),
        "bio_ht_dilution_invalid",
        {"row": 2, "column": "field 6", "value": "1:4"},
        "Row 2, column 'field 6': '1:4' is not a dilution written as 1/N.",
    ),
    (
        _edited(V6, 7, 3, "PEPs_ID392"),
        "layout_identifier_changed",
        {"row": 7, "column": "batch identifier", "value": "PEPs_ID392", "first_row": 2},
        "Row 7, column 'batch identifier': 'PEPs_ID392' differs from 'PEPs_ID391' in row 2.",
    ),
    (
        _edited(V6, 6, 2, " "),
        "layout_sample_code_missing",
        {"row": 6, "column": "sample identifier"},
        "Row 6, column 'sample identifier' has no sample code.",
    ),
    (
        _edited(V6, 9, 1, "20.10.2022 09:46:16"),
        "timestamp_locale_ambiguous",
        {"row": 9, "column": "measurement time"},
        (
            "Row 9, column 'measurement time': timestamp '20.10.2022 09:46:16' uses a "
            "locale-ambiguous numeric date."
        ),
    ),
    (
        _edited(V6, 3, 13, "x"),
        "bio_ht_field_count",
        {"row": 3, "fields": 26, "expected": 13},
        "Row 3 has 26 fields, but a Cedex Bio HT row of this version has 13.",
    ),
    (
        _edited(V6, 2, 2, "Plate1\x00_1"),
        "csv_parse_invalid",
        {"failure": "nul_character", "row": 2, "column_position": 2},
        "Row 2, cell 3 holds a NUL character.",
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
        f"{code}:{context.get('column', context.get('failure', 'width'))}"
        for _, code, context, _ in REFUSALS
    ],
)
def test_a_file_that_breaks_a_rule_is_refused_naming_where(data, code, context, message):
    refused, detail = _refusal(data, V6_MAP)

    assert refused == code
    assert {key: detail[key] for key in context} == context
    assert safe_failure_message(refused, detail) == message


def test_a_censored_result_reads_as_its_bound_and_a_range_flag_alone_censors_nothing():
    analytes = {code: code.lower() for code in (*V7_READ.split(), *V7_CENSORED)}
    data = _edited(V7, 2, 9, "> TEST RNG")

    read = _read(data, analytes)

    assert [
        (row.row_number, row.value, row.censoring, row.quality, row.deviation_note)
        for row in read.rows
        if row.quality == "suspect"
    ] == [
        (2, 0.241, None, "suspect", "Cedex Bio HT flag '> TEST RNG'"),
        (3, 10.04, "left", "suspect", "Cedex Bio HT flag '< TEST RNG'"),
        (7, 80.0, "left", "suspect", "Cedex Bio HT flag '< TEST RNG'"),
        (16, 4.0, "left", "suspect", "Cedex Bio HT flag '< TEST RNG'"),
        (20, 0.264, "right", "suspect", "Cedex Bio HT flag '> TEST RNG'"),
        (21, 2812.19, None, "suspect", "Cedex Bio HT flag 'v'"),
    ]
    assert {row.censoring for row in read.rows if row.quality == "good"} == {None}


@pytest.mark.parametrize(
    ("text", "value", "censoring"),
    [
        ("< 3.5", 3.5, "left"),
        ("≤3.5E1", 35.0, "left"),
        ("  >  0.25 ", 0.25, "right"),
        ("≥ -1", -1.0, "right"),
    ],
)
def test_a_leading_sign_makes_the_result_a_bound(text, value, censoring):
    read = _read(_edited(V6, 2, 10, text), V6_MAP)

    assert (read.rows[0].row_number, read.rows[0].value, read.rows[0].censoring) == (
        2,
        value,
        censoring,
    )


@pytest.mark.parametrize("text", ["<abc", "< ", "<<1", "~5", "<=5", "> 1,5", "≥"])
def test_a_sign_before_anything_but_a_number_is_not_a_number(text):
    refused, detail = _refusal(_edited(V6, 2, 10, text), V6_MAP)

    assert (refused, detail["row"], detail["column"], detail["value"]) == (
        "value_not_numeric",
        2,
        "result",
        text,
    )
    assert safe_failure_message(refused, detail) == (
        f"Row 2, column 'result': {text!r} is not a number."
    )


def test_a_bound_that_is_not_finite_refuses_as_a_value_does():
    refused, detail = _refusal(_edited(V6, 2, 10, "> inf"), V6_MAP)

    assert (refused, detail["row"], detail["value"]) == ("non_finite_value", 2, "> inf")


def test_a_row_cut_short_is_refused():
    lines = _bytes(V7).split(b"\n")
    lines[3] = b"\t".join(lines[3].split(b"\t")[:12])

    code, detail = _refusal(b"\n".join(lines), dict.fromkeys(["GLN2B", "AC2B", "ASPB"]))

    assert (code, detail["row"], detail["fields"], detail["expected"]) == (
        "bio_ht_field_count",
        4,
        12,
        13,
    )


@pytest.mark.parametrize(
    ("position", "text", "code", "column"),
    [
        (9, "UNKNOWN", "bio_ht_code_unknown", "flag"),
        (7, "1/0", "bio_ht_dilution_invalid", "dilution"),
        (5, "invalid preparation", "bio_ht_dilution_invalid", "field 6"),
    ],
    ids=["flag", "dilution", "field_6"],
)
def test_a_row_whose_test_is_set_aside_still_keeps_the_format(position, text, code, column):
    data = _edited(V6, 3, position, text)

    refused, detail = _refusal(data, {**V6_MAP, "GLC3B": None})

    assert (refused, detail["row"], detail["column"], detail["value"]) == (code, 3, column, text)


def test_a_naive_measurement_time_without_a_declared_timezone_refuses():
    code, detail = _refusal(_bytes(V6), V6_MAP, timezone=None)

    assert (code, detail["row"], detail["column"]) == (
        "timestamp_timezone_required",
        2,
        "measurement time",
    )


def test_a_stored_interpretation_whose_options_no_longer_read_is_unsupported():
    options = CedexBioHtOptions(reader="cedex_bio_ht", analytes=V6_MAP)
    interpretation = options.interpretation("UTC")
    stale = replace(interpretation, options='{"reader": "x"}')

    with pytest.raises(LayoutRefusal) as caught:
        CedexBioHtReader.read(_bytes(V6), stale)

    assert caught.value.code == "source_interpretation_unsupported"
