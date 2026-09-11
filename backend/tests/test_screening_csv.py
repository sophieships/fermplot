from uuid import UUID, uuid4

import pytest

from app.core.screening_limits import MAX_ROWS, REPORTED_PROBLEM_LIMIT
from app.core.source_interpretation import SourceInterpretation
from app.models.domain import ScreeningImportMode, ScreeningPlateFormat
from app.services.screening_csv import (
    ScreeningColumnMapping,
    ScreeningMapping,
    ScreeningMappingError,
    canonical_well,
    parse_screening_csv,
)

OD = UUID("11111111-1111-4111-8111-111111111111")
GLUCOSE = UUID("22222222-2222-4222-8222-222222222222")
UNIT = UUID("33333333-3333-4333-8333-333333333333")

UTC = SourceInterpretation(kind="assay", timezone=None)
BERLIN = SourceInterpretation(kind="assay", timezone="Europe/Berlin")


def culture_mapping(**overrides):
    fields = {
        "mode": ScreeningImportMode.CULTURE_ENDPOINT,
        "plate_format": ScreeningPlateFormat.PLATE_96,
        "columns": (ScreeningColumnMapping("od600", OD, UNIT),),
    }
    return ScreeningMapping(**{**fields, **overrides})


def assay_mapping(**overrides):
    fields = {
        "mode": ScreeningImportMode.SAMPLE_ASSAY,
        "plate_format": ScreeningPlateFormat.PLATE_384,
        "columns": (ScreeningColumnMapping("od600", OD, UNIT),),
    }
    return ScreeningMapping(**{**fields, **overrides})


def parse(text, mapping=None, interpretation=UTC):
    payload = text.encode("utf-8") if isinstance(text, str) else text
    return parse_screening_csv(
        payload, mapping or culture_mapping(), interpretation=interpretation
    )


def codes(manifest):
    return [problem.code for problem in manifest.problems]


CULTURE_HEADER = "plate_key,well,sample_code,od600\n"


def test_culture_rows_normalize_wells_and_keep_original_text():
    manifest = parse(CULTURE_HEADER + "P1,a1,S-1,0.42\nP1,B12,S-2,1.5\n")

    assert manifest.problem_total == 0
    assert [(row.well, row.well_source_text) for row in manifest.rows] == [
        ("A01", "a1"),
        ("B12", "B12"),
    ]
    assert manifest.rows[0].original_cells == {
        "plate_key": "P1",
        "well": "a1",
        "sample_code": "S-1",
        "od600": "0.42",
    }
    assert manifest.rows[0].observations[0].value == 0.42
    assert manifest.rows[0].observations[0].source_text == "0.42"
    assert manifest.rows[0].source_time.frame == "absent"


def test_a1_and_a01_collide_on_the_same_plate():
    manifest = parse(CULTURE_HEADER + "P1,A1,S-1,0.42\nP1,a01,S-2,0.51\n")

    assert codes(manifest) == ["well_duplicate"]
    assert manifest.problems[0].row == 3
    assert [row.row_number for row in manifest.rows] == [2]


def test_the_same_well_on_two_plates_is_not_a_duplicate():
    manifest = parse(CULTURE_HEADER + "P1,A1,S-1,0.42\nP2,A01,S-2,0.51\n")

    assert manifest.problem_total == 0
    assert [row.plate_key for row in manifest.rows] == ["P1", "P2"]


def test_a_96_well_plate_rejects_a_384_well_coordinate():
    manifest = parse(CULTURE_HEADER + "P1,I01,S-1,0.42\nP1,A13,S-2,0.5\n")

    assert codes(manifest) == ["well_off_plate", "well_off_plate"]
    assert manifest.rows == ()


def test_a_384_well_plate_accepts_p24():
    assert canonical_well("p24", ScreeningPlateFormat.PLATE_384) == "P24"
    assert canonical_well("p24", ScreeningPlateFormat.PLATE_96) is None
    assert canonical_well("A0", ScreeningPlateFormat.PLATE_384) is None
    assert canonical_well("AA1", ScreeningPlateFormat.PLATE_384) is None


def test_a_384_culture_file_parses_every_well():
    rows = [
        f"P1,{chr(ord('A') + index // 24)}{index % 24 + 1:02d},S-{index},{index / 100}"
        for index in range(384)
    ]
    manifest = parse(
        CULTURE_HEADER + "\n".join(rows) + "\n",
        culture_mapping(plate_format=ScreeningPlateFormat.PLATE_384),
    )

    assert manifest.problem_total == 0
    assert len(manifest.rows) == 384
    assert manifest.rows[-1].well == "P24"


def test_an_empty_cell_is_no_observation_and_never_zero():
    mapping = culture_mapping(
        columns=(
            ScreeningColumnMapping("od600", OD, UNIT),
            ScreeningColumnMapping("glucose", GLUCOSE, None),
        )
    )
    manifest = parse(
        "plate_key,well,sample_code,od600,glucose\nP1,A1,S-1,0.42,\n", mapping
    )

    assert manifest.problem_total == 0
    assert [obs.column for obs in manifest.rows[0].observations] == ["od600"]


def test_a_row_with_no_mapped_value_is_a_problem_and_is_not_imported():
    manifest = parse(CULTURE_HEADER + "P1,A1,S-1,\n")

    assert codes(manifest) == ["row_without_observation"]
    assert manifest.rows == ()


@pytest.mark.parametrize(
    "cell,code",
    [
        ("inf", "value_nonfinite"),
        ("NaN", "value_nonfinite"),
        ("<0.05", "value_censored_undeclared"),
        ("> 10", "value_censored_undeclared"),
        ("ND", "value_censored_undeclared"),
        ("BLQ", "value_censored_undeclared"),
        ("about 3", "value_not_numeric"),
    ],
)
def test_rejected_cells_keep_their_reason(cell, code):
    manifest = parse(CULTURE_HEADER + f"P1,A1,S-1,{cell}\n")

    assert codes(manifest) == [code, "row_without_observation"]
    assert manifest.problems[0].value == cell
    assert manifest.rows == ()


def test_a_good_row_survives_a_neighbours_bad_cell():
    manifest = parse(CULTURE_HEADER + "P1,A1,S-1,oops\nP1,A2,S-2,0.9\n")

    assert codes(manifest) == ["value_not_numeric", "row_without_observation"]
    assert [row.well for row in manifest.rows] == ["A02"]


def test_no_time_column_invents_no_origin():
    manifest = parse(CULTURE_HEADER + "P1,A1,S-1,0.42\n")

    time = manifest.rows[0].source_time
    assert (time.frame, time.elapsed_hours, time.observed_ts_utc, time.origin_ts_utc) == (
        "absent",
        None,
        None,
        None,
    )


def test_a_relative_only_row_keeps_no_absolute_field():
    manifest = parse(
        "plate_key,well,sample_code,sample_time_hours,od600\nP1,A1,S-1,24.5,0.42\n"
    )

    time = manifest.rows[0].source_time
    assert time.frame == "relative"
    assert time.elapsed_hours == 24.5
    assert time.observed_ts_utc is None
    assert time.origin_ts_utc is None


def test_a_relative_row_carries_the_origin_the_file_declared():
    manifest = parse(
        "plate_key,well,sample_code,sample_time_hours,run_origin_ts_utc,od600\n"
        "P1,A1,S-1,24.5,2026-03-01T12:00:00Z,0.42\n"
    )

    time = manifest.rows[0].source_time
    assert time.frame == "relative"
    assert time.elapsed_hours == 24.5
    assert time.observed_ts_utc is None
    assert time.origin_ts_utc.isoformat() == "2026-03-01T12:00:00+00:00"


def test_a_declared_origin_with_nothing_to_anchor_is_refused():
    manifest = parse(
        "plate_key,well,sample_code,run_origin_ts_utc,od600\n"
        "P1,A1,S-1,2026-03-01T12:00:00Z,0.42\n"
    )

    assert codes(manifest) == ["time_origin_unanchored"]
    assert manifest.rows == ()


def test_an_absolute_sample_time_is_an_observation_not_an_origin():
    manifest = parse(
        "plate_key,well,sample_code,sample_ts_utc,od600\n"
        "P1,A1,S-1,2026-03-01T12:00:00Z,0.42\n"
    )

    time = manifest.rows[0].source_time
    assert time.frame == "absolute"
    assert time.observed_ts_utc.isoformat() == "2026-03-01T12:00:00+00:00"
    assert time.origin_ts_utc is None


def test_elapsed_and_absolute_together_need_a_declared_origin():
    manifest = parse(
        "plate_key,well,sample_code,sample_time_hours,sample_ts_utc,od600\n"
        "P1,A1,S-1,24,2026-03-01T12:00:00Z,0.42\n"
    )

    assert codes(manifest) == ["time_origin_required"]
    assert manifest.rows == ()


def test_a_declared_origin_must_agree_with_the_elapsed_column():
    header = (
        "plate_key,well,sample_code,sample_time_hours,sample_ts_utc,run_origin_ts_utc,od600\n"
    )
    agreeing = parse(
        header + "P1,A1,S-1,24,2026-03-02T12:00:00Z,2026-03-01T12:00:00Z,0.42\n"
    )
    disagreeing = parse(
        header + "P1,A1,S-1,25,2026-03-02T12:00:00Z,2026-03-01T12:00:00Z,0.42\n"
    )

    assert agreeing.problem_total == 0
    assert agreeing.rows[0].source_time.frame == "anchored"
    assert agreeing.rows[0].source_time.origin_ts_utc.isoformat() == "2026-03-01T12:00:00+00:00"
    assert codes(disagreeing) == ["time_inconsistent"]
    assert disagreeing.rows == ()


def test_a_naive_timestamp_needs_a_declared_timezone():
    text = "plate_key,well,sample_code,sample_ts_utc,od600\nP1,A1,S-1,2026-03-01 12:00,0.42\n"

    assert codes(parse(text)) == ["timestamp_timezone_required"]

    declared = parse(text, interpretation=BERLIN)
    assert declared.problem_total == 0
    assert declared.rows[0].source_time.observed_ts_utc.isoformat() == "2026-03-01T11:00:00+00:00"


def test_a_bom_and_mixed_case_header_normalizes():
    manifest = parse("﻿Plate_Key,WELL,Sample_Code, od600 \nP1,A1,S-1,0.42\n")

    assert manifest.problem_total == 0
    assert manifest.original_columns == ("Plate_Key", "WELL", "Sample_Code", "od600")
    assert manifest.rows[0].original_cells["Plate_Key"] == "P1"


def test_a_duplicate_header_stops_the_parse():
    manifest = parse("plate_key,well,sample_code,od600,OD600\nP1,A1,S-1,0.42,0.5\n")

    assert codes(manifest) == ["header_duplicate"]
    assert manifest.rows == ()


def test_a_missing_required_column_names_itself():
    manifest = parse("plate_key,well,od600\nP1,A1,0.42\n")

    assert codes(manifest) == ["column_missing"]
    assert manifest.problems[0].column == "sample_code"


def test_a_missing_mapped_column_names_itself():
    manifest = parse("plate_key,well,sample_code,other\nP1,A1,S-1,0.42\n")

    assert codes(manifest) == ["mapped_column_missing"]
    assert manifest.problems[0].column == "od600"


def test_a_row_wider_than_the_header_is_rejected():
    manifest = parse(CULTURE_HEADER + "P1,A1,S-1,0.42,extra\n")

    assert codes(manifest) == ["row_width_mismatch"]
    assert manifest.rows == ()


def test_the_row_limit_is_enforced_before_row_validation():
    body = "".join(f"P{index},A1,S-{index},0.1\n" for index in range(MAX_ROWS + 1))
    manifest = parse(CULTURE_HEADER + body)

    assert codes(manifest) == ["row_limit_exceeded"]
    assert manifest.rows == ()


def test_invalid_utf8_is_reported_before_parsing():
    manifest = parse(b"plate_key,well,sample_code,od600\nP1,A1,S-\xff1,0.42\n")

    assert codes(manifest) == ["file_encoding_invalid"]


def test_only_the_first_hundred_problems_are_reported_and_all_are_counted():
    body = "".join(
        f"P1,{chr(ord('A') + index // 24)}{index % 24 + 1:02d},S-{index},oops\n"
        for index in range(96)
    )
    manifest = parse(
        CULTURE_HEADER + body, culture_mapping(plate_format=ScreeningPlateFormat.PLATE_384)
    )

    assert manifest.problem_total == 192
    assert len(manifest.problems) == REPORTED_PROBLEM_LIMIT


def test_sample_assay_rows_carry_replicate_identity():
    manifest = parse(
        "sample_id,assay_plate_key,well,technical_replicate_id,acquisition_ts_utc,od600\n"
        "S-1,AP1,A1,r1,2026-03-01T12:00:00Z,0.42\n"
        "S-1,AP1,A2,r2,2026-03-01T12:00:00Z,0.44\n",
        assay_mapping(),
    )

    assert manifest.problem_total == 0
    assert [row.sample_reference for row in manifest.rows] == ["S-1", "S-1"]
    assert [row.technical_replicate_id for row in manifest.rows] == ["r1", "r2"]
    assert manifest.rows[0].sample_code is None


def test_a_sample_assay_file_still_requires_its_own_columns():
    manifest = parse(CULTURE_HEADER + "P1,A1,S-1,0.42\n", assay_mapping())

    assert sorted(problem.column for problem in manifest.problems) == [
        "assay_plate_key",
        "sample_id",
        "technical_replicate_id",
    ]


def test_identical_bytes_and_mapping_give_one_manifest_digest():
    text = CULTURE_HEADER + "P1,A1,S-1,0.42\n"

    assert parse(text).digest == parse(text).digest
    assert parse(text).digest != parse(text + "P1,A2,S-2,0.5\n").digest


def test_the_mapping_digest_changes_with_the_mapped_unit():
    assert culture_mapping().digest != culture_mapping(
        columns=(ScreeningColumnMapping("od600", OD, None),)
    ).digest


@pytest.mark.parametrize(
    "columns,message",
    [
        ((), "at least one metric column"),
        (
            tuple(ScreeningColumnMapping(f"m{index}", uuid4(), None) for index in range(13)),
            "at most 12 metric columns",
        ),
        (
            (ScreeningColumnMapping("od600", OD, None), ScreeningColumnMapping("od600", OD, None)),
            "names one column twice",
        ),
        (
            (ScreeningColumnMapping("well", OD, None),),
            "cannot map the structural columns",
        ),
    ],
)
def test_an_unusable_mapping_is_refused_before_any_bytes_are_read(columns, message):
    with pytest.raises(ScreeningMappingError, match=message):
        culture_mapping(columns=columns)


@pytest.mark.parametrize("cell", ["x" * 70000, "😀" * 17000])
def test_screening_original_cells_over_storage_bound_are_preview_problems(cell):
    manifest = parse("plate_key,well,sample_code,od600,note\nP1,A1,S1,1," + cell + "\n")
    assert codes(manifest) == ["original_cells_too_large"]
    assert manifest.rows == ()
    assert manifest.problems[0].row == 2
