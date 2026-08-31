"""Unit tests for assay CSV parsing and validation."""

import tempfile
from pathlib import Path

import pytest

from app.core.source_interpretation import current_interpretation
from app.services import assay_csv
from app.services.assay_csv import AssayCSVError, parse_assay_csv, summarize_assay_csv


def _write_csv(content: str) -> str:
    tmpdir = tempfile.mkdtemp()
    path = Path(tmpdir) / "assay.csv"
    path.write_text(content, encoding="utf-8")
    return str(path)


def test_parse_assay_csv_localizes_naive_timestamp_in_declared_zone():
    path = _write_csv(
        "sample_code,sample_timestamp,analyte,value,unit\n"
        "S-1,2025-07-15T08:00:00,glucose,4.2,g/L\n"
    )

    rows = parse_assay_csv(
        path,
        current_interpretation("assay", "America/Los_Angeles"),
    )

    assert rows[0].sample_ts_utc.isoformat() == "2025-07-15T15:00:00+00:00"
    assert rows[0].timestamp_timezone == "America/Los_Angeles"


def test_parse_assay_csv_reads_rows_and_metadata():
    """A well-formed assay CSV should parse into ordered, typed rows."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,method,preparation,"
        "dilution_factor,deviation_note\n"
        "S-1,8,glucose,4.2,g/L,HPLC,filtered,5,late draw\n"
        "S-1,8,lactate,1.1,g/L,HPLC,filtered,,\n"
        "S-2,24,glucose,3.0,g/L,,,,\n"
    )

    rows = parse_assay_csv(path)

    assert len(rows) == 3
    first = rows[0]
    assert first.row_number == 2
    assert first.sample_code == "S-1"
    assert first.sample_time_hours == 8.0
    assert first.analyte == "glucose"
    assert first.value == 4.2
    assert first.unit == "g/L"
    assert first.method == "HPLC"
    assert first.preparation == "filtered"
    assert first.dilution_factor == 5.0
    assert first.deviation_note == "late draw"
    assert first.quality == "good"

    # Optional cells left blank become None, not empty strings.
    assert rows[1].dilution_factor is None
    assert rows[1].deviation_note is None
    assert rows[2].method is None


def test_parse_assay_csv_supports_timestamp_anchor():
    """A sample_timestamp column should populate the UTC timestamp anchor."""
    path = _write_csv(
        "sample_code,sample_timestamp,analyte,value,unit\n"
        "S-1,2025-01-01T08:00:00Z,glucose,4.2,g/L\n"
    )

    rows = parse_assay_csv(path)

    assert rows[0].sample_ts_utc is not None
    assert rows[0].sample_ts_utc.year == 2025
    assert rows[0].sample_ts_raw == "2025-01-01T08:00:00Z"
    assert rows[0].sample_time_hours is None


@pytest.mark.parametrize(
    ("field", "first_metadata", "second_metadata", "first_value", "second_value"),
    [
        ("sample_name", "Alpha,8,,Seed", "Beta,8,,Seed", "Alpha", "Beta"),
        ("sample_time_hours", "Alpha,8,,Seed", "Alpha,9,,Seed", 8.0, 9.0),
        (
            "sample_timestamp",
            "Alpha,,2025-01-01T08:00:00Z,Seed",
            "Alpha,,2025-01-01T09:00:00Z,Seed",
            "2025-01-01T08:00:00Z",
            "2025-01-01T09:00:00Z",
        ),
        ("phase_label", "Alpha,8,,Seed", "Alpha,8,,Production", "Seed", "Production"),
    ],
)
def test_parse_assay_csv_rejects_conflicting_sample_metadata(
    field, first_metadata, second_metadata, first_value, second_value
):
    """Conflicting sample metadata should identify values and physical rows."""
    path = _write_csv(
        "sample_code,sample_name,sample_time_hours,sample_timestamp,phase_label,"
        "analyte,value,unit\n"
        f"S-1,{first_metadata},glucose,4.2,g/L\n"
        "\n"
        f"S-1,{second_metadata},lactate,1.1,g/L\n"
    )

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    message = str(caught.value)
    assert "S-1" in message
    assert field in message
    assert repr(first_value) in message
    assert repr(second_value) in message
    assert "row 2" in message
    assert "row 4" in message


def test_parse_assay_csv_accepts_compatible_repeated_sample_metadata():
    """Equivalent values, blanks, and complementary anchors should coexist."""
    path = _write_csv(
        "sample_code,sample_name,sample_time_hours,sample_timestamp,phase_label,"
        "analyte,value,unit\n"
        "S-1, Alpha ,8,2025-01-01T08:00:00Z, Seed ,glucose,4.2,g/L\n"
        "S-1,Alpha,8.0,2025-01-01T02:00:00-06:00,Seed,lactate,1.1,g/L\n"
        "S-1,   ,8,   ,   ,ethanol,0.2,g/L\n"
        "S-2,Later,24,,Production,glucose,3.0,g/L\n"
        "S-2,Later,,2025-01-02T00:00:00Z,Production,lactate,0.8,g/L\n"
    )

    rows = parse_assay_csv(path)

    assert len(rows) == 5
    assert rows[0].sample_ts_raw == "2025-01-01T08:00:00Z"
    assert rows[1].sample_ts_raw == "2025-01-01T02:00:00-06:00"
    assert rows[2].sample_name is None
    assert rows[2].sample_ts_utc is None
    assert rows[2].phase_label is None
    assert rows[3].sample_time_hours == 24.0
    assert rows[3].sample_ts_utc is None
    assert rows[4].sample_time_hours is None
    assert rows[4].sample_ts_utc is not None


def test_parse_assay_csv_missing_required_column():
    """Missing a required column should raise a clear structural error."""
    path = _write_csv("sample_code,sample_time_hours,value,unit\nS-1,8,4.2,g/L\n")

    with pytest.raises(AssayCSVError, match="missing required columns"):
        parse_assay_csv(path)


def test_parse_assay_csv_missing_time_anchor_column():
    """Lacking both time-anchor columns should raise a structural error."""
    path = _write_csv("sample_code,analyte,value,unit\nS-1,glucose,4.2,g/L\n")

    with pytest.raises(AssayCSVError, match="sample_time_hours or sample_timestamp"):
        parse_assay_csv(path)


def test_parse_assay_csv_empty_data_rows():
    """A header-only assay CSV should raise rather than succeed silently."""
    path = _write_csv("sample_code,sample_time_hours,analyte,value,unit\n")

    with pytest.raises(AssayCSVError, match="no data rows"):
        parse_assay_csv(path)


def test_parse_assay_csv_row_missing_sample_code():
    """A blank required cell should raise a row-scoped error."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\n,8,glucose,4.2,g/L\n"
    )

    with pytest.raises(AssayCSVError, match="Row 2: sample_code is required"):
        parse_assay_csv(path)


def test_parse_assay_csv_non_numeric_value():
    """A non-numeric value cell should raise a row-scoped error."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,high,g/L\n"
    )

    with pytest.raises(AssayCSVError, match="Row 2: value must be numeric"):
        parse_assay_csv(path)


def test_parse_assay_csv_row_missing_time_anchor_value():
    """A row with the time columns present but blank should raise."""
    path = _write_csv(
        "sample_code,sample_time_hours,sample_timestamp,analyte,value,unit\n"
        "S-1,,,glucose,4.2,g/L\n"
    )

    with pytest.raises(AssayCSVError, match="Row 2: provide sample_time_hours"):
        parse_assay_csv(path)


def test_parse_assay_csv_non_positive_dilution():
    """Dilution factor must be strictly positive."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,dilution_factor\n"
        "S-1,8,glucose,4.2,g/L,0\n"
    )

    with pytest.raises(AssayCSVError, match="dilution_factor must be greater than 0"):
        parse_assay_csv(path)


def test_parse_assay_csv_invalid_quality():
    """Quality must belong to the locked good/suspect/bad vocabulary."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,quality\n"
        "S-1,8,glucose,4.2,g/L,questionable\n"
    )

    with pytest.raises(AssayCSVError, match="quality must be one of"):
        parse_assay_csv(path)


def test_parse_assay_csv_accepts_valid_quality():
    """A valid non-default quality value should be preserved."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,quality\n"
        "S-1,8,glucose,4.2,g/L,suspect\n"
    )

    rows = parse_assay_csv(path)

    assert rows[0].quality == "suspect"


def test_parse_assay_csv_rejects_ragged_row():
    """A row with more fields than the header must be rejected, not left-shifted."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "S-1,8,glucose,4.2,g/L,EXTRA,MORE\n"
    )

    with pytest.raises(AssayCSVError, match="more columns than the header"):
        parse_assay_csv(path)


@pytest.mark.parametrize(
    ("normalized_name", "first_position"),
    [
        ("sample_code", 1),
        ("sample_timestamp", 2),
        ("value", 4),
        ("unit", 5),
    ],
)
def test_duplicate_assay_headers_are_coded_before_values_can_collapse(
    normalized_name,
    first_position,
):
    """Identity-bearing duplicate fields report both one-based positions (#648)."""
    path = _write_csv(
        "sample_code,sample_timestamp,analyte,value,unit,"
        f"{normalized_name}\n"
    )

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    assert caught.value.code == "assay_header_duplicate"
    assert caught.value.context == {
        "normalized_name": normalized_name,
        "first_position": first_position,
        "duplicate_position": 6,
    }
    assert f"columns {first_position} and 6" in str(caught.value)


@pytest.mark.parametrize("variant", [" VALUE ", "Value", "\ufeffvalue"])
def test_duplicate_headers_normalize_whitespace_case_and_bom(variant):
    path = _write_csv(
        "sample_code,sample_timestamp,analyte,value,unit," f"{variant}\n"
    )

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    assert caught.value.code == "assay_header_duplicate"
    assert caught.value.context == {
        "normalized_name": "value",
        "first_position": 4,
        "duplicate_position": 6,
    }


def test_duplicate_header_rejects_before_row_validation(monkeypatch):
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,value\n"
        "S-1,8,glucose,4.2,g/L,not-a-number\n"
    )

    def fail_if_rows_are_validated(*args, **kwargs):
        raise AssertionError("duplicate header reached row validation")

    monkeypatch.setattr(assay_csv, "_rows_from_records", fail_if_rows_are_validated)

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    assert caught.value.code == "assay_header_duplicate"


def test_empty_normalized_header_is_coded():
    path = _write_csv("sample_code,sample_time_hours,analyte,value,unit,   \n")

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    assert caught.value.code == "assay_header_empty"
    assert caught.value.context == {"position": 6}


@pytest.mark.parametrize("bad_value", ["nan", "inf", "-inf", "1e999", "NaN", "Infinity"])
def test_parse_assay_csv_rejects_non_finite_value(bad_value):
    """Non-finite numeric cells must be rejected rather than silently ingested."""
    path = _write_csv(
        f"sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,{bad_value},g/L\n"
    )

    with pytest.raises(AssayCSVError, match="must be a finite number"):
        parse_assay_csv(path)


def test_parse_assay_csv_rejects_non_finite_dilution():
    """A non-finite dilution factor must not slip past the positivity guard."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,dilution_factor\n"
        "S-1,8,glucose,4.2,g/L,inf\n"
    )

    with pytest.raises(AssayCSVError, match="must be a finite number"):
        parse_assay_csv(path)


def test_parse_assay_csv_skips_blank_lines():
    """Blank lines between rows should be ignored, not treated as empty rows."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "S-1,8,glucose,4.2,g/L\n"
        "\n"
        "S-2,24,glucose,3.0,g/L\n"
    )

    rows = parse_assay_csv(path)

    assert len(rows) == 2
    # Physical line numbers survive the blank-line skip.
    assert rows[1].row_number == 4


def test_parse_assay_csv_empty_file_raises_clean_error():
    """An unreadable/empty file should raise AssayCSVError, not a raw pandas error."""
    path = _write_csv("")

    with pytest.raises(AssayCSVError):
        parse_assay_csv(path)


def test_summarize_assay_csv_empty_file_raises_clean_error():
    """summarize must funnel empty-file errors through AssayCSVError for a clean 400."""
    path = _write_csv("")

    with pytest.raises(AssayCSVError):
        summarize_assay_csv(parse_assay_csv(path))


def test_summarize_assay_csv_counts_samples_and_results():
    """The upload summary should report distinct samples and total results."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "S-1,8,glucose,4.2,g/L\n"
        "S-1,8,lactate,1.1,g/L\n"
        "S-2,24,glucose,3.0,g/L\n"
    )

    summary = summarize_assay_csv(parse_assay_csv(path))

    assert summary["total_rows"] == 3
    assert summary["result_count"] == 3
    assert summary["sample_count"] == 2
    assert summary["original_columns"] == [
        "sample_code",
        "sample_time_hours",
        "analyte",
        "value",
        "unit",
    ]


def test_summarize_assay_csv_rejects_conflicting_sample_metadata():
    """Summary validation should enforce the same grouped sample rules as parsing."""
    path = _write_csv(
        "sample_code,sample_name,sample_time_hours,analyte,value,unit\n"
        "S-1,Alpha,8,glucose,4.2,g/L\n"
        "S-1,Beta,8,lactate,1.1,g/L\n"
    )

    with pytest.raises(AssayCSVError, match="conflicting sample_name"):
        summarize_assay_csv(parse_assay_csv(path))
