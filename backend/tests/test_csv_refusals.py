"""The plain CSV parser reads a tidy file in full or refuses it, naming the rule and cell (#2028)."""

from pathlib import Path

import pytest

from app.core.csv_processor import CSVProcessor
from app.core.record_producers import ParseResult
from app.services.ingestion_failure_messages import safe_failure_message

STRESS = Path(__file__).parent / "fixtures" / "intake_stress"

TEMPERATURE = "Temperature (°C)"


def _parse(path) -> ParseResult:
    return CSVProcessor().parse_to_raw(str(path))


def _readings(result) -> list[tuple[int, str, str, str]]:
    return [
        (record["row_index"], record["column_name"], record["time_raw"], record["value_raw"])
        for record in result["raw_records"]
    ]


@pytest.mark.parametrize(
    ("fixture", "readings"),
    [
        ("control_tidy", [(0, TEMPERATURE, "0", "37"), (1, TEMPERATURE, "1", "37.5")]),
        (
            "side_by_side",
            [
                (0, TEMPERATURE, "0", "37"),
                (1, TEMPERATURE, "0.5", "37.2"),
                (2, TEMPERATURE, "1", "37.5"),
                (0, "DO (%)", "0", "50"),
                (1, "DO (%)", "1", "49"),
            ],
        ),
        (
            "vendor_headers",
            [
                (row, column, time, value)
                for column, values in (
                    ("pO2", ("50", "49")),
                    ("DO.PV", ("51", "50")),
                    ("STIRR [rpm]", ("300", "350")),
                    ("Temp.PV [°C]", ("37", "37.5")),
                    ("pH.Value", ("7", "6.9")),
                )
                for row, (time, value) in enumerate(zip(("0", "1"), values, strict=True))
            ],
        ),
        (
            "several_vessels_numeric",
            [
                (0, "Vessel", "0", "1"),
                (1, "Vessel", "0", "2"),
                (2, "Vessel", "1", "1"),
                (3, "Vessel", "1", "2"),
                (0, TEMPERATURE, "0", "37"),
                (1, TEMPERATURE, "0", "36"),
                (2, TEMPERATURE, "1", "37.5"),
                (3, TEMPERATURE, "1", "36.5"),
            ],
        ),
    ],
)
def test_a_tidy_stress_file_reads_in_full(fixture, readings):
    result = _parse(STRESS / f"{fixture}.csv")

    assert result["success"] is True
    assert _readings(result) == readings


@pytest.mark.parametrize(
    ("fixture", "code", "context"),
    [
        ("metadata_6_lines", "csv_parse_invalid", {"failure": "tokenize", "line": 7}),
        (
            "metadata_6_rectangular",
            "csv_time_column_missing",
            {"headers": ["Instrument", "Controller 7", "Unnamed: 2"], "header_count": 3},
        ),
        ("units_row", "time_not_numeric", {"row": 2, "column": "Time (h)", "value": "h"}),
        (
            "semicolon_decimal_comma",
            "csv_parse_invalid",
            {"failure": "extra_fields", "header_fields": 1},
        ),
        ("timestamp_german", "timestamp_locale_ambiguous", {"value": "01.11.2026 13:00:00"}),
        ("timestamp_us_ampm", "timestamp_locale_ambiguous", {"value": "11/1/2026 1:00:00 PM"}),
        ("elapsed_hms", "time_not_numeric", {"row": 2, "value": "00:00:00"}),
        ("elapsed_hms_partial", "time_not_numeric", {"row": 3, "value": "01:30:00"}),
        (
            "decimal_comma_partial",
            "value_not_numeric",
            {"row": 2, "column": TEMPERATURE, "value": "37,0"},
        ),
        (
            "elapsed_decimal_days",
            "csv_time_column_missing",
            {"headers": ["Time (d)", TEMPERATURE]},
        ),
        ("long_distinct_times", "value_not_numeric", {"column": "tag name", "value": "Temp.PV"}),
        ("long_same_time", "value_not_numeric", {"column": "tag name", "value": "Temp.PV"}),
        ("several_vessels_relative", "value_not_numeric", {"column": "Vessel", "value": "V1"}),
        ("several_vessels_timestamp", "value_not_numeric", {"column": "Vessel", "value": "V1"}),
        (
            "utf8_tab",
            "csv_time_column_missing",
            {"headers": ["Time (h)\tTemperature (°C)"]},
        ),
        ("utf16le_bom_tab", "csv_parse_invalid", {"failure": "decode"}),
        ("controller_semicolon_german", "csv_parse_invalid", {}),
        (
            "preamble_units_row",
            "csv_time_column_missing",
            {"headers": ["Instrument", "Controller 7", "Unnamed: 2", "Unnamed: 3"]},
        ),
        ("long_vessels_select", "value_not_numeric", {"column": "Vessel", "value": "V1"}),
    ],
)
def test_a_stress_file_the_parser_cannot_read_in_full_is_refused(fixture, code, context):
    result = _parse(STRESS / f"{fixture}.csv")

    assert result["success"] is False
    assert result["error_code"] == code
    assert result["raw_records"] == []
    assert context.items() <= result.get("error_context", {}).items()


def test_windows_csv_explains_the_encoding_error(tmp_path):
    path = tmp_path / "windows.csv"
    path.write_bytes("Time (h),Temperature (°C)\n0,25\n".encode("cp1252"))
    result = _parse(path)
    assert safe_failure_message(result["error_code"], result["error_context"]) == (
        "The file does not decode as UTF-8 at byte 22."
    )


def test_every_stress_fixture_has_an_expected_outcome():
    covered = {
        "control_tidy",
        "side_by_side",
        "vendor_headers",
        "several_vessels_numeric",
        "metadata_6_lines",
        "metadata_6_rectangular",
        "units_row",
        "semicolon_decimal_comma",
        "timestamp_german",
        "timestamp_us_ampm",
        "elapsed_hms",
        "elapsed_hms_partial",
        "decimal_comma_partial",
        "elapsed_decimal_days",
        "long_distinct_times",
        "long_same_time",
        "several_vessels_relative",
        "several_vessels_timestamp",
        "utf8_tab",
        "utf16le_bom_tab",
        "controller_semicolon_german",
        "preamble_units_row",
        "long_vessels_select",
    }

    assert {path.stem for path in STRESS.glob("*.csv")} == covered


@pytest.mark.parametrize(
    ("csv_text", "code", "context"),
    [
        (
            "Vessel,Time (h),OD\nV1,0,1\n",
            "csv_column_before_time",
            {"column": "Vessel", "column_position": 0},
        ),
        (
            "Time (h),OD\n0,1\nend,\n",
            "time_not_numeric",
            {"row": 3, "row_index": 1, "column": "Time (h)", "field": "time_hours", "value": "end"},
        ),
        (
            "Timestamp,OD\n2025-01-01T00:00:00Z,1\nend of export,\n",
            "timestamp_format_invalid",
            {"row": 3, "column": "Timestamp", "value": "end of export"},
        ),
        (
            "Time (h),OD\n0,1\n,2\n",
            "time_missing",
            {
                "row": 3,
                "row_index": 1,
                "column": "Time (h)",
                "field": "time_hours",
                "value": "",
                "value_column": "OD",
            },
        ),
        (
            "Time (h),OD\n0,1\n1,sensor fault\n",
            "value_not_numeric",
            {"row": 3, "row_index": 1, "column": "OD", "field": "value", "value": "sensor fault"},
        ),
        (
            "Time (h),OD\n0,1\n1,\x002\n",
            "csv_parse_invalid",
            {"failure": "nul_byte", "line": 3},
        ),
        (
            "Time (h),OD\n0,1\n2,2\n1,\n",
            "clock_restart",
            {
                "row": 4,
                "row_index": 2,
                "column": "Time (h)",
                "field": "time_hours",
                "value": "1",
                "previous_row": 3,
                "previous_value": "2",
            },
        ),
    ],
)
def test_each_rule_refuses_the_file_and_names_where(write_csv, csv_text, code, context):
    result = _parse(write_csv(csv_text))

    assert result["success"] is False
    assert result["error_code"] == code
    assert result["raw_records"] == []
    assert context.items() <= result["error_context"].items()


@pytest.mark.parametrize(
    "csv_text",
    [
        ",Time (h),OD\n,0,1\n,1,2\n",
        "Time (h),OD\n0,1\n,\n1,2\n",
        "Time (h),OD,Time (h),DO\n5,1,0,50\n6,2,1,49\n",
    ],
    ids=["empty leading column", "blank row", "clocks of two tables"],
)
def test_what_carries_no_reading_does_not_refuse_the_file(write_csv, csv_text):
    result = _parse(write_csv(csv_text))

    assert result["success"] is True
    assert len(result["raw_records"]) in {2, 4}


@pytest.mark.parametrize(
    ("csv_text", "total_rows"),
    [("Time (h),OD\n", 0), ("Time (h),OD\n0,n/a\n1,\n", 2)],
    ids=["header only", "only missing cells"],
)
def test_a_file_with_no_reading_parses_to_no_records(write_csv, csv_text, total_rows):
    result = _parse(write_csv(csv_text))

    assert result["success"] is True
    assert result["raw_records"] == []
    assert result["metadata"]["total_rows"] == total_rows


def test_a_repeated_relative_time_is_two_readings(write_csv):
    result = _parse(write_csv("Time (h),OD\n0,1\n0,2\n1,3\n"))

    assert result["success"] is True
    assert [record["time_hours"] for record in result["raw_records"]] == [0.0, 0.0, 1.0]


@pytest.mark.parametrize(
    ("code", "detail", "message"),
    [
        (
            "csv_parse_invalid",
            {"failure": "tokenize", "line": 7},
            "Row 7 could not be split into cells. Check its separators and quotes.",
        ),
        (
            "no_columns_matched_metric_catalog",
            {"unresolved_columns": ["DO", "Oxygen"]},
            "No metrics matched these columns: 'DO', 'Oxygen'.",
        ),
        (
            "csv_time_column_missing",
            {"headers": ["Time (d)", "pH"], "header_count": 2},
            "The file has no 'Time (h)' or 'Timestamp' column. Its headers are 'Time (d)', 'pH'.",
        ),
        (
            "csv_column_before_time",
            {"column": "Vessel", "column_position": 0},
            (
                "Column 'Vessel' comes before the first 'Time (h)' or 'Timestamp' column, "
                "so its readings have no time."
            ),
        ),
        (
            "value_not_numeric",
            {"row": 2, "column": "DO", "value": "x" * 70},
            f"Row 2, column 'DO': '{'x' * 60}…' is not a number.",
        ),
        (
            "time_not_numeric",
            {"row": 1, "column": "Time (h)", "value": "00:00:00"},
            "Row 1, column 'Time (h)': '00:00:00' is not a number.",
        ),
        (
            "time_missing",
            {"row": 4, "column": "Time (h)", "value": "", "value_column": "DO"},
            "Row 4, column 'Time (h)' has no time for the reading in column 'DO'.",
        ),
        (
            "clock_restart",
            {
                "row": 3,
                "column": "Time (h)",
                "value": "1",
                "previous_row": 2,
                "previous_value": "2",
            },
            "Row 3, column 'Time (h)': time '1' is earlier than '2' in row 2.",
        ),
        (
            "non_finite_value",
            {"row": 3, "column": "OD", "value": "inf"},
            "Row 3, column 'OD': 'inf' is not a finite number.",
        ),
        (
            "non_finite_value",
            {
                "row_index": 1,
                "channel": "Glucose",
                "time": "1",
                "value": "1e308",
                "unit": "g/L",
                "canonical_unit": "mg/L",
            },
            "Channel 'Glucose' at time '1': '1e308' g/L is too large to convert to mg/L.",
        ),
        (
            "non_finite_value",
            {
                "row": 3,
                "column": "value",
                "value": "1e+308",
                "unit": "g/L",
                "canonical_unit": "mg/L",
            },
            "Row 3, column 'value': '1e+308' g/L is too large to convert to mg/L.",
        ),
        (
            "timestamp_locale_ambiguous",
            {
                "row": 2,
                "column": "timestamp",
                "value": "01.11.2026 13:00:00",
                "rule": "uses a locale-ambiguous numeric date",
            },
            (
                "Row 2, column 'timestamp': timestamp '01.11.2026 13:00:00' "
                "uses a locale-ambiguous numeric date."
            ),
        ),
    ],
)
def test_the_safe_message_names_the_cell(code, detail, message):
    assert safe_failure_message(code, detail) == message
