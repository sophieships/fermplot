"""Unit tests for assay CSV parsing and validation."""

from dataclasses import replace
from pathlib import Path

import pytest

from app.core import nucleoview, vi_cell_xr
from app.core.assay_rows import AssayCSVError
from app.core.cedex_bio_ht import CedexBioHtOptions
from app.core.nucleoview import NucleoViewOptions
from app.core.profiled_samples import samples_interpretation
from app.core.source_interpretation import current_interpretation
from app.core.vi_cell_xr import ViCellXrOptions
from app.services import assay_csv
from app.services.assay_csv import parse_assay_csv, summarize_assay_csv
from app.services.assay_sample_metadata import resolve_sample_metadata
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, profile

ANALYSERS = Path(__file__).parent / "fixtures" / "analysers"
BIO_HT_V7 = ANALYSERS / "roche_cedex_bioht_v7_example_01.txt"
VI_CELL_XR = ANALYSERS / "Beckman_Vi-Cell-XR_example07_instrumentOutput.txt"
NUCLEOVIEW = ANALYSERS / "chemometec_nucleoview_example05.csv"


def test_parse_assay_csv_localizes_naive_timestamp_in_declared_zone(write_csv):
    path = write_csv(
        "sample_code,sample_timestamp,analyte,value,unit\nS-1,2025-07-15T08:00:00,glucose,4.2,g/L\n"
    )

    rows = parse_assay_csv(
        path,
        current_interpretation("assay", "America/Los_Angeles"),
    )

    assert rows[0].sample_ts_utc.isoformat() == "2025-07-15T15:00:00+00:00"
    assert rows[0].timestamp_timezone == "America/Los_Angeles"


def test_parse_assay_csv_reads_rows_and_metadata(write_csv):
    path = write_csv(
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

    assert rows[1].dilution_factor is None
    assert rows[1].deviation_note is None
    assert rows[2].method is None


def test_parse_assay_csv_supports_timestamp_anchor(write_csv):
    path = write_csv(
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
    field,
    first_metadata,
    second_metadata,
    first_value,
    second_value,
    write_csv,
):
    path = write_csv(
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


def test_parse_assay_csv_accepts_compatible_repeated_sample_metadata(write_csv):
    path = write_csv(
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


def test_parse_assay_csv_missing_required_column(write_csv):
    path = write_csv("sample_code,sample_time_hours,value,unit\nS-1,8,4.2,g/L\n")

    with pytest.raises(AssayCSVError, match="missing required columns"):
        parse_assay_csv(path)


def test_parse_untimed_assay_csv(write_csv):
    path = write_csv("sample_code,analyte,value,unit\nS-1,glucose,4.2,g/L\n")

    (row,) = parse_assay_csv(path).rows
    assert row.sample_time_hours is row.sample_ts_utc is None
    assert row.sample_code == "S-1" and row.value == 4.2


def test_parse_assay_csv_empty_data_rows(write_csv):
    path = write_csv("sample_code,sample_time_hours,analyte,value,unit\n")

    with pytest.raises(AssayCSVError, match="no data rows"):
        parse_assay_csv(path)


def test_parse_assay_csv_row_missing_sample_code(write_csv):
    path = write_csv("sample_code,sample_time_hours,analyte,value,unit\n,8,glucose,4.2,g/L\n")

    with pytest.raises(AssayCSVError, match="Row 2: sample_code is required"):
        parse_assay_csv(path)


def test_parse_assay_csv_non_numeric_value(write_csv):
    path = write_csv("sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,high,g/L\n")

    with pytest.raises(AssayCSVError, match="Row 2: value must be numeric"):
        parse_assay_csv(path)


def test_parse_assay_csv_preserves_a_row_with_blank_time_fields(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,sample_timestamp,analyte,value,unit\nS-1,,,glucose,4.2,g/L\n"
    )

    (row,) = parse_assay_csv(path).rows
    assert row.sample_time_hours is row.sample_ts_utc is None
    assert row.analyte == "glucose" and row.value == 4.2


def test_parse_assay_csv_non_positive_dilution(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,dilution_factor\n"
        "S-1,8,glucose,4.2,g/L,0\n"
    )

    with pytest.raises(AssayCSVError, match="dilution_factor must be greater than 0"):
        parse_assay_csv(path)


def test_parse_assay_csv_reads_a_sample_volume_once_per_sample(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,sample_volume_ml,analyte,value,unit\n"
        "S-1,8,100,glucose,4.2,g/L\n"
        "S-1,8,,lactate,1.1,g/L\n"
        "S-2,24,,glucose,3.0,g/L\n"
    )

    resolved = resolve_sample_metadata(parse_assay_csv(path).rows)

    assert (resolved["S-1"].volume_ml, resolved["S-2"].volume_ml) == (100.0, None)


@pytest.mark.parametrize(
    ("cells", "message"),
    [
        ("S-1,8,0,glucose,4.2,g/L\n", "Row 2: sample_volume_ml must be greater than 0"),
        (
            "S-1,8,100,glucose,4.2,g/L\nS-1,8,120,lactate,1.1,g/L\n",
            "Sample 'S-1' has conflicting sample_volume_ml values 100.0 (row 2) and 120.0 (row 3)",
        ),
    ],
)
def test_parse_assay_csv_refuses_a_bad_sample_volume(cells, message, write_csv):
    path = write_csv("sample_code,sample_time_hours,sample_volume_ml,analyte,value,unit\n" + cells)

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    assert str(caught.value) == message


def test_parse_assay_csv_invalid_quality(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,quality\n"
        "S-1,8,glucose,4.2,g/L,questionable\n"
    )

    with pytest.raises(AssayCSVError, match="quality must be one of"):
        parse_assay_csv(path)


def test_parse_assay_csv_accepts_valid_quality(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,quality\nS-1,8,glucose,4.2,g/L,suspect\n"
    )

    rows = parse_assay_csv(path)

    assert rows[0].quality == "suspect"


def test_parse_assay_csv_rejects_ragged_row(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L,EXTRA,MORE\n"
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
    write_csv,
):
    """Identity-bearing duplicate fields report both one-based positions (#648)."""
    path = write_csv(f"sample_code,sample_timestamp,analyte,value,unit,{normalized_name}\n")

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
def test_duplicate_headers_normalize_whitespace_case_and_bom(variant, write_csv):
    path = write_csv(f"sample_code,sample_timestamp,analyte,value,unit,{variant}\n")

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    assert caught.value.code == "assay_header_duplicate"
    assert caught.value.context == {
        "normalized_name": "value",
        "first_position": 4,
        "duplicate_position": 6,
    }


def test_duplicate_header_rejects_before_row_validation(monkeypatch, write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,value\n"
        "S-1,8,glucose,4.2,g/L,not-a-number\n"
    )

    def fail_if_rows_are_validated(*args, **kwargs):
        raise AssertionError("duplicate header reached row validation")

    monkeypatch.setattr(assay_csv, "_rows_from_records", fail_if_rows_are_validated)

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    assert caught.value.code == "assay_header_duplicate"


def test_empty_normalized_header_is_coded(write_csv):
    path = write_csv("sample_code,sample_time_hours,analyte,value,unit,   \n")

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    assert caught.value.code == "assay_header_empty"
    assert caught.value.context == {"position": 6}


def test_assay_headers_match_case_insensitively_and_retain_original_case(write_csv):
    path = write_csv(
        " Sample_Code , SAMPLE_TIME_HOURS,Analyte,Value,Unit \nS-1,8,glucose,4.2,g/L\n"
    )

    result = parse_assay_csv(path)

    assert result[0].sample_code == "S-1"
    assert result.original_columns == (
        "Sample_Code",
        "SAMPLE_TIME_HOURS",
        "Analyte",
        "Value",
        "Unit",
    )


@pytest.mark.parametrize("bad_value", ["inf", "-inf", "1e999", "Infinity"])
def test_parse_assay_csv_rejects_non_finite_value(bad_value, write_csv):
    path = write_csv(
        f"sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,{bad_value},g/L\n"
    )

    with pytest.raises(AssayCSVError, match="must be a finite number"):
        parse_assay_csv(path)


def test_parse_assay_csv_rejects_non_finite_dilution(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,dilution_factor\n"
        "S-1,8,glucose,4.2,g/L,inf\n"
    )

    with pytest.raises(AssayCSVError, match="must be a finite number"):
        parse_assay_csv(path)


def test_parse_assay_csv_skips_blank_lines(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "S-1,8,glucose,4.2,g/L\n"
        "\n"
        "S-2,24,glucose,3.0,g/L\n"
    )

    rows = parse_assay_csv(path)

    assert len(rows) == 2
    assert rows[1].row_number == 4


def test_summarize_assay_csv_empty_file_raises_clean_error(write_csv):
    path = write_csv("")

    with pytest.raises(AssayCSVError):
        summarize_assay_csv(parse_assay_csv(path))


def test_summarize_assay_csv_counts_samples_and_results(write_csv):
    path = write_csv(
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


def test_summarize_assay_csv_rejects_conflicting_sample_metadata(write_csv):
    path = write_csv(
        "sample_code,sample_name,sample_time_hours,analyte,value,unit\n"
        "S-1,Alpha,8,glucose,4.2,g/L\n"
        "S-1,Beta,8,lactate,1.1,g/L\n"
    )

    with pytest.raises(AssayCSVError, match="conflicting sample_name"):
        summarize_assay_csv(parse_assay_csv(path))


@pytest.mark.parametrize("method", ["HPLC", "different method"])
def test_duplicate_sample_analyte_is_rejected_with_both_rows(method, write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,method\n"
        "S-1,8,glucose,4,g/L,HPLC\n"
        f"S-1,8,glucose,4,g/L,{method}\n"
    )
    with pytest.raises(AssayCSVError) as error:
        parse_assay_csv(path)
    assert error.value.code == "assay_duplicate_result"
    assert error.value.context["row"] == 3
    assert error.value.context["previous_row"] == 2
    assert str(error.value) == "Rows 2 and 3 repeat glucose for sample S-1."


def test_duplicate_identity_includes_only_declared_repeat_columns(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,aliquot,repeat\n"
        "S10,10,glucose,5,g/L,,2\nS10,10,glucose,5.4,g/L,,2\n"
    )
    with pytest.raises(AssayCSVError) as error:
        parse_assay_csv(path)
    assert error.value.context == {
        "row": 3,
        "previous_row": 2,
        "sample_code": "S10",
        "analyte": "glucose",
        "aliquot": None,
        "repeat": 2,
    }
    assert str(error.value) == (
        "Rows 2 and 3 repeat glucose for sample S10. Shared repeat fields are aliquot blank, repeat 2."
    )


def test_assay_csv_rejects_an_overwide_blank_record(write_csv):
    path = write_csv("sample_code,sample_time_hours,analyte,value\nS-1,8,glucose,4.2\n,,,,\n")
    with pytest.raises(AssayCSVError) as refused:
        parse_assay_csv(path)
    assert str(refused.value) == "Row 3: has more columns than the header"


@pytest.mark.parametrize(
    ("parser_version", "timestamp_policy"),
    [
        ("fermplot_csv_v2", "strict_iso8601_v1"),
        ("fermplot_csv_v3", "strict_iso8601_v9"),
    ],
)
@pytest.mark.parametrize(
    "csv_text",
    [
        "sample_code,sample_timestamp,analyte,value,unit\nS-1,2025-01-01T08:00:00Z,glucose,4.2,g/L\n",
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,1.5,glucose,4.2,g/L\n",
    ],
    ids=["timestamp", "hours_only"],
)
def test_plain_assay_csv_under_an_unavailable_profile_refuses_before_any_row(
    parser_version, timestamp_policy, csv_text, write_csv
):
    profile = replace(
        current_interpretation("assay", "UTC"),
        parser_version=parser_version,
        timestamp_policy=timestamp_policy,
    )

    with pytest.raises(AssayCSVError) as refused:
        parse_assay_csv(write_csv(csv_text), profile)

    assert refused.value.code == "source_interpretation_unsupported"
    assert refused.value.context == {
        "parser_version": parser_version,
        "timestamp_policy": timestamp_policy,
    }


@pytest.mark.parametrize(
    ("current", "data", "values"),
    [
        (
            CedexBioHtOptions(
                reader="cedex_bio_ht", analytes={"GLN2B": "glutamine_conc", "AC2B": "acetate_conc"}
            ).interpretation("UTC"),
            b"\n".join(BIO_HT_V7.read_bytes().split(b"\n")[:3]),
            [(0.241, None), (10.04, "left")],
        ),
        (
            samples_interpretation(
                profile(
                    ["Sample", "Time (h)", "Glucose (g/L)"],
                    [SAMPLE_CODE, HOURS, analyte("glucose")],
                    target="samples",
                ),
                None,
            ),
            b"Sample,Time (h),Glucose (g/L)\nS1,0,5\nS2,1,<0.1\n",
            [(5.0, None), (0.1, "left")],
        ),
        (
            ViCellXrOptions(
                reader="vi_cell_xr",
                analytes=dict.fromkeys(vi_cell_xr.SPEC.results)
                | {
                    "Viability (%)": "viability_percent",
                    "Total cells / ml (x 10^6)": "total_cell_density",
                },
            ).interpretation("UTC"),
            VI_CELL_XR.read_bytes().replace(
                b"Total cells / ml (x 10^6) : 90.2", b"Total cells / ml (x 10^6) : > 50"
            ),
            [(97.0, None), (50.0, "right")],
        ),
        (
            NucleoViewOptions(
                reader="nucleoview",
                analytes=dict.fromkeys(nucleoview.SPEC.results)
                | {
                    "Viability (%)": "viability_percent",
                    "Estimated cell diameter [um]": "cell_diameter",
                },
            ).interpretation(None),
            NUCLEOVIEW.read_bytes(),
            [(68.2, None), (8.0, "left")],
        ),
    ],
    ids=["cedex_bio_ht", "samples", "vi_cell_xr", "nucleoview"],
)
def test_assay_readers_preserve_reporting_bounds(current, data, values, tmp_path):
    path = tmp_path / "source"
    path.write_bytes(data)

    read = parse_assay_csv(str(path), current)
    assert [(row.value, row.censoring) for row in read.rows] == values


def test_parse_assay_csv_refuses_a_note_whose_quote_never_closes(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,deviation_note\n"
        "S-1,0,glucose,20.0,g/L,on time\n"
        'S-2,8,glucose,12.5,g/L,"late draw\n'
        "S-3,16,glucose,6.1,g/L,on time\n"
        "S-4,24,glucose,0.4,g/L,on time\n"
    )

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    assert caught.value.code == "assay_csv_invalid"
    assert caught.value.context == {"row": 3, "reason": "quote_unterminated"}


def test_parse_assay_csv_refuses_a_note_whose_quote_closes_on_the_next_sample(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,deviation_note\n"
        'S-2,8,glucose,12.5,g/L,"late draw\n'
        'S-3,16,glucose,6.1,g/L,"on time"\n'
    )

    with pytest.raises(AssayCSVError) as caught:
        parse_assay_csv(path)

    assert caught.value.code == "assay_csv_invalid"
    assert caught.value.context == {"row": 2, "reason": "quote_misplaced"}


def test_parse_assay_csv_keeps_multiline_and_escaped_quote_notes(write_csv):
    path = write_csv(
        "sample_code,sample_time_hours,analyte,value,unit,deviation_note\n"
        'S-1,0,glucose,20.0,g/L,"late draw\nsecond syringe"\n'
        'S-2,8,glucose,12.5,g/L,"seen as ""cloudy"""\n'
    )

    rows = parse_assay_csv(path).rows

    assert [(row.sample_code, row.deviation_note) for row in rows] == [
        ("S-1", "late draw\nsecond syringe"),
        ("S-2", 'seen as "cloudy"'),
    ]
