"""Unit tests for assay CSV parsing and validation."""

import tempfile
from pathlib import Path

import pytest

from app.services.assay_csv import AssayCSVError, parse_assay_csv, summarize_assay_csv


def _write_csv(content: str) -> str:
    tmpdir = tempfile.mkdtemp()
    path = Path(tmpdir) / "assay.csv"
    path.write_text(content, encoding="utf-8")
    return str(path)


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
        summarize_assay_csv(path)


def test_summarize_assay_csv_counts_samples_and_results():
    """The upload summary should report distinct samples and total results."""
    path = _write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "S-1,8,glucose,4.2,g/L\n"
        "S-1,8,lactate,1.1,g/L\n"
        "S-2,24,glucose,3.0,g/L\n"
    )

    summary = summarize_assay_csv(path)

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
