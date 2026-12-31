"""A samples profile reads each row's sample, time and analyte values, or refuses the file."""

import json
from datetime import UTC, datetime

import pytest

from app.core.layout_profile.grammar import parse_profile
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.samples import read_samples
from tests.layout_profile_fixtures import (
    HOURS,
    SAMPLE_CODE,
    SERIES_KEY,
    analyte,
    document,
    profile,
    timestamp,
    value,
)
from tests.workbook_fixtures import PERCENT, PERCENT_HUNDREDTHS, Cell, one_sheet, sheet_profile

TEXT = {"role": "unread", "reason": "text"}
STAMP = timestamp("mm/dd/yyyy hh:mm")
PLATE = (
    ["Sample", "Time (h)", "Glucose (g/L)", "Lactate", "Note"],
    [SAMPLE_CODE, HOURS, analyte("glucose"), analyte("lactate_conc", "g/L"), TEXT],
)


def _samples(find, columns, **fields):
    return profile(find, columns, target="samples", **fields)


def _refusal(data, layout, timezone=None):
    with pytest.raises(LayoutRefusal) as caught:
        read_samples(data, layout, timezone=timezone)
    return caught.value.code, caught.value.context


@pytest.mark.parametrize(
    ("find", "columns", "fields"),
    [
        (["t", "v"], [HOURS, analyte("glucose")], {}),
        (["s", "r", "t", "v"], [SAMPLE_CODE, SAMPLE_CODE, HOURS, analyte("glucose")], {}),
        (["s", "t", "u", "v"], [SAMPLE_CODE, HOURS, HOURS, analyte("glucose")], {}),
        (["s", "t", "v"], [SAMPLE_CODE, HOURS, value(1)], {}),
        (["s", "t", "v", "w"], [SAMPLE_CODE, HOURS, value(1), analyte("glucose")], {}),
        (["s", "t", "v"], [SAMPLE_CODE, HOURS, TEXT], {}),
        (["s", "t", "v", "w"], [SAMPLE_CODE, HOURS, analyte("ph"), analyte("ph")], {}),
        (["s", "t", "v"], [SAMPLE_CODE, HOURS, analyte("ph")], {"shape": "long"}),
        (["s", "t", "v"], [SAMPLE_CODE, HOURS, analyte(" ph")], {}),
        (["s", "t", "v"], [SAMPLE_CODE, HOURS, analyte("ph", "")], {}),
        (["s", "t", "v"], [SAMPLE_CODE, HOURS, analyte("ph", "pH ")], {}),
    ],
)
def test_a_samples_profile_without_one_sample_time_and_distinct_analytes_is_refused(
    find, columns, fields
):
    with pytest.raises(LayoutRefusal) as caught:
        parse_profile(json.dumps(document(find, columns, target="samples", **fields)))

    assert caught.value.code == "layout_profile_invalid"


@pytest.mark.parametrize(
    ("find", "columns"),
    [
        (["t", "v", "w"], [HOURS, value(), analyte("glucose", "g/L")]),
        (["s", "t", "v"], [SAMPLE_CODE, HOURS, value(1)]),
    ],
)
def test_a_timeseries_profile_has_no_sample_code_or_analyte_column(find, columns):
    with pytest.raises(LayoutRefusal) as caught:
        parse_profile(json.dumps(document(find, columns)))

    assert caught.value.code == "layout_profile_invalid"


def test_each_analyte_cell_is_a_row_with_its_sample_time_and_unit():
    data = b"Sample,Time (h),Glucose (g/L),Lactate,Note\nS1,0,5.1,0.2,ok\nS2,24.5,4.0,,late\n"

    rows = read_samples(data, _samples(*PLATE), timezone=None).rows

    assert [
        (r.row_number, r.sample_code, r.sample_time_hours, r.analyte, r.value, r.unit) for r in rows
    ] == [
        (2, "S1", 0.0, "glucose", 5.1, "g/L"),
        (2, "S1", 0.0, "lactate_conc", 0.2, "g/L"),
        (3, "S2", 24.5, "glucose", 4.0, "g/L"),
    ]
    assert [row.source_field for row in rows] == ["Glucose (g/L)", "Lactate", "Glucose (g/L)"]
    assert {row.sample_ts_utc for row in rows} == {None}


def test_a_samples_profile_reads_repeat_identity_for_each_analyte_cell():
    layout = _samples(
        ["Sample", "Time", "Glucose", "Aliquot", "Injection", "Repeat"],
        [
            SAMPLE_CODE,
            HOURS,
            analyte("glucose", "g/L"),
            {"role": "aliquot"},
            {"role": "injection"},
            {"role": "repeat"},
        ],
        units="none",
    )
    rows = read_samples(
        b"Sample,Time,Glucose,Aliquot,Injection,Repeat\nS10,10,5.0,A,I1,1\nS10,10,5.4,A,I2,2\n",
        layout,
        timezone=None,
    ).rows
    assert [(r.value, r.aliquot, r.injection, r.repeat_ordinal) for r in rows] == [
        (5.0, "A", "I1", 1),
        (5.4, "A", "I2", 2),
    ]


def test_a_naive_sample_time_is_placed_in_the_declared_timezone():
    layout = _samples(
        ["Sample", "Taken", "VCD"],
        [SAMPLE_CODE, STAMP, analyte("viable_cell_density", "10^6 cells/mL")],
        units="none",
    )

    (row,) = read_samples(
        b"Sample,Taken,VCD\nA,3/21/2022 16:56,0.75\n", layout, timezone="Europe/Berlin"
    ).rows

    assert (row.sample_ts_utc, row.sample_ts_raw, row.timestamp_timezone, row.unit) == (
        datetime(2022, 3, 21, 15, 56, tzinfo=UTC),
        "3/21/2022 16:56",
        "Europe/Berlin",
        "10^6 cells/mL",
    )
    assert row.sample_time_hours is None


def test_a_units_row_states_an_analyte_unit():
    layout = _samples(
        ["Sample", "Time", "Gln"],
        [SAMPLE_CODE, HOURS, analyte("glutamine_conc")],
        units="row_below_header",
    )

    (row,) = read_samples(b"Sample,Time,Gln\n,h,[mM]\nS1,1,0.56\n", layout, timezone=None).rows

    assert (row.row_number, row.unit) == (3, "mM")


def test_a_series_select_reads_only_the_selected_vessel():
    layout = _samples(
        ["Reactor", "Sample", "Time (h)", "VCD"],
        [SERIES_KEY, SAMPLE_CODE, HOURS, analyte("viable_cell_density", "10^6 cells/mL")],
        series="R1",
    )

    rows = read_samples(
        b"Reactor,Sample,Time (h),VCD\nR1,S1,0,1\nR2,S2,0,2\n", layout, timezone=None
    ).rows

    assert [(row.sample_code, row.value) for row in rows] == [("S1", 1.0)]


@pytest.mark.parametrize(
    ("data", "code", "cell"),
    [
        (b"S1,0,10.00%,1,\n", "layout_display_scaled", (2, "Glucose (g/L)", "value", "10.00%")),
        (b",0,5.1,1,\n", "layout_sample_code_missing", (2, "Sample", "sample_code", "")),
        (b"S1,,5.1,,\n", "time_missing", (2, "Time (h)", "time_hours", "")),
        (b"S1,1 h,5.1,,\n", "time_not_numeric", (2, "Time (h)", "time_hours", "1 h")),
        (b"S1,0,<abc,1,\n", "value_not_numeric", (2, "Glucose (g/L)", "value", "<abc")),
        (b"S1,0,< ,1,\n", "value_not_numeric", (2, "Glucose (g/L)", "value", "< ")),
        (b"S1,0,<<1,1,\n", "value_not_numeric", (2, "Glucose (g/L)", "value", "<<1")),
        (b"S1,0,~5,1,\n", "value_not_numeric", (2, "Glucose (g/L)", "value", "~5")),
        (b"S1,0,1,>=5,\n", "value_not_numeric", (2, "Lactate", "value", ">=5")),
        (b"S1,0,>inf,1,\n", "non_finite_value", (2, "Glucose (g/L)", "value", ">inf")),
    ],
)
def test_a_cell_that_breaks_a_rule_refuses_the_file_and_names_the_cell(data, code, cell):
    header = b"Sample,Time (h),Glucose (g/L),Lactate,Note\n"

    refused, context = _refusal(header + data, _samples(*PLATE))

    assert refused == code
    assert (context["row"], context["column"], context["field"], context["value"]) == cell


def test_an_analyte_cell_with_a_leading_sign_reads_as_a_censored_bound():
    layout = _samples(*PLATE, delimiter="semicolon", decimal=",")
    data = (
        "Sample;Time (h);Glucose (g/L);Lactate;Note\n"
        "S1;0;<0,5; ≤ 1,5 ;\n"
        "S2;1;>2;≥3,25;\n"
        "S3;2;4,5;;\n"
    ).encode()

    rows = read_samples(data, layout, timezone=None).rows

    assert [(r.sample_code, r.analyte, r.value, r.censoring) for r in rows] == [
        ("S1", "glucose", 0.5, "left"),
        ("S1", "lactate_conc", 1.5, "left"),
        ("S2", "glucose", 2.0, "right"),
        ("S2", "lactate_conc", 3.25, "right"),
        ("S3", "glucose", 4.5, None),
    ]


def test_a_bound_reads_under_the_declared_decimal_comma():
    layout = _samples(*PLATE, delimiter="semicolon", decimal=",")

    code, context = _refusal(b"Sample;Time (h);Glucose (g/L);Lactate;Note\nS1;0;<0.5;;\n", layout)

    assert (code, context["row"], context["value"]) == ("value_not_numeric", 2, "<0.5")


def test_a_naive_sample_time_without_a_declared_timezone_refuses():
    layout = _samples(["Sample", "Taken", "pH"], [SAMPLE_CODE, STAMP, analyte("ph", "pH")])

    code, context = _refusal(b"Sample,Taken,pH\nA,3/21/2022 16:56,7.1\n", layout)

    assert (code, context["row"], context["column"]) == ("timestamp_timezone_required", 2, "Taken")


@pytest.mark.parametrize(
    ("units", "data", "cell"),
    [
        ("in_header", b"Sample,Time,Flow Time\nS1,1,7.5\n", (1, "header", "Flow Time")),
        ("none", b"Sample,Time,Flow Time\nS1,1,7.5\n", (1, "header", "Flow Time")),
        ("row_below_header", b"Sample,Time,Flow Time\n,h,\nS1,1,7.5\n", (2, "unit", "")),
    ],
)
def test_an_analyte_whose_unit_neither_file_nor_profile_states_refuses(units, data, cell):
    layout = _samples(
        ["Sample", "Time", "Flow Time"],
        [SAMPLE_CODE, HOURS, analyte("chemistry_flow_time")],
        units=units,
    )

    code, context = _refusal(data, layout)

    assert code == "layout_unit_missing"
    assert (context["row"], context["field"], context["value"]) == cell
    assert (context["column"], context["metric"]) == ("Flow Time", "chemistry_flow_time")


def test_a_file_unit_that_differs_from_the_profile_unit_refuses():
    layout = _samples(
        ["Sample", "Time (h)", "Glucose (mM)"], [SAMPLE_CODE, HOURS, analyte("glucose", "g/L")]
    )

    code, context = _refusal(b"Sample,Time (h),Glucose (mM)\nS1,1,5\n", layout)

    assert code == "layout_unit_conflict"
    assert (context["row"], context["value"], context["declared_unit"]) == (1, "mM", "g/L")


def test_a_sample_code_longer_than_a_sample_holds_refuses():
    code, context = _refusal(
        b"Sample,Time (h),Glucose (g/L),Lactate,Note\n" + b"S" * 101 + b",0,5.1,,\n",
        _samples(*PLATE),
    )

    assert (code, context["bound"], context["row"], context["found"]) == (
        "layout_bound_exceeded",
        "sample_code_chars",
        2,
        101,
    )


def test_a_samples_sheet_reads_its_typed_cells_and_refuses_at_a_sheet_cell():
    layout = sheet_profile(*PLATE, target="samples")
    rows = [list(PLATE[0]), ["S1", 0, 5.1, 0.2, "ok"], ["S2", 24.5, 4, None, "late"], [None, 30, 3]]

    with pytest.raises(LayoutRefusal) as caught:
        read_samples(one_sheet(rows), layout, timezone=None)
    read = read_samples(one_sheet(rows[:3]), layout, timezone=None).rows

    assert [
        (r.row_number, r.sample_code, r.sample_time_hours, r.analyte, r.value) for r in read
    ] == [
        (2, "S1", 0.0, "glucose", 5.1),
        (2, "S1", 0.0, "lactate_conc", 0.2),
        (3, "S2", 24.5, "glucose", 4.0),
    ]
    assert (caught.value.code, caught.value.context["cell"]) == (
        "layout_sample_code_missing",
        "'Vessel 1'!A4",
    )


def test_a_missing_unit_under_a_two_row_sheet_header_names_the_units_row_cell():
    layout = sheet_profile(
        ["Sample", "Time", "Group / Flow Time"],
        [SAMPLE_CODE, HOURS, analyte("chemistry_flow_time")],
        header_rows=2,
        units="row_below_header",
        target="samples",
    )
    rows = [
        [None, None, "Group"],
        ["Sample", "Time", "Flow Time"],
        [None, "h", None],
        ["S1", 1, 7.5],
    ]

    code, context = _refusal(one_sheet(rows), layout)

    assert (code, context["cell"], context["field"]) == (
        "layout_unit_missing",
        "'Vessel 1'!C3",
        "unit",
    )


def _sheet_samples(rows, **fields):
    layout = sheet_profile(*PLATE, target="samples", **fields)
    sheet = one_sheet([list(PLATE[0]), *rows])
    return [
        (r.row_number, r.sample_code, r.analyte, r.value)
        for r in read_samples(sheet, layout, timezone=None).rows
    ]


def test_a_text_sheet_cell_states_a_bound_and_a_typed_number_is_exact():
    layout = sheet_profile(*PLATE, target="samples")
    sheet = one_sheet([list(PLATE[0]), ["S1", 0, "<0.1", 0.2, None]])

    rows = read_samples(sheet, layout, timezone=None).rows

    assert [(r.analyte, r.value, r.censoring) for r in rows] == [
        ("glucose", 0.1, "left"),
        ("lactate_conc", 0.2, None),
    ]


def test_a_typed_analyte_number_is_read_as_stored_under_a_decimal_comma():
    read = _sheet_samples([["S1", 0, 7.1, "0,2", None]], decimal=",")

    assert read == [(2, "S1", "glucose", 7.1), (2, "S1", "lactate_conc", 0.2)]


def test_a_typed_analyte_zero_is_read_where_a_text_zero_is_a_missing_marker():
    read = _sheet_samples([["S1", 0, 0, None, None], ["S2", 1, "0", 1, None]], missing=("0",))

    assert read == [
        (2, "S1", "glucose", 0.0),
        (3, "S2", "glucose", None),
        (3, "S2", "lactate_conc", 1.0),
    ]


def test_a_typed_analyte_number_whose_format_scales_its_display_refuses():
    layout = sheet_profile(*PLATE, target="samples")
    sheet = one_sheet([list(PLATE[0]), ["S1", 0, Cell(0.95, PERCENT), None, None]])

    code, context = _refusal(sheet, layout)

    assert (code, context["cell"], context["format"]) == (
        "layout_display_scaled",
        "'Vessel 1'!C2",
        "0%",
    )


VOLUME = {"role": "sample_volume", "unit": "mL"}
MEASURED = {"role": "sample_storage", "origin": "measured"}
LABEL = {"role": "sample_storage"}


def _condition_sheet(volume, storage, storage_column=MEASURED, **fields):
    find = ["Sample", "Time (h)", "Glucose (g/L)", "Volume (mL)", "Storage"]
    columns = [SAMPLE_CODE, HOURS, analyte("glucose"), VOLUME, storage_column]
    layout = sheet_profile(find, columns, target="samples", **fields)
    return one_sheet([find, ["S1", 0, 5.1, volume, storage]]), layout


def _conditions(*cells, **fields):
    data, layout = _condition_sheet(*cells, **fields)
    (row,) = read_samples(data, layout, timezone=None).rows
    return row.volume_ml, row.storage_condition


def _celsius(degrees):
    return {"temperature_c": degrees, "origin": "measured"}


@pytest.mark.parametrize("decimal", [".", ","])
def test_typed_volume_and_temperature_numbers_are_read_as_stored(decimal):
    assert _conditions(2.5, -20.5, decimal=decimal) == (2.5, _celsius(-20.5))


def test_text_volume_and_temperature_cells_follow_the_declared_decimal():
    assert _conditions("2,5", "-20,5", decimal=",") == (2.5, _celsius(-20.5))


def test_a_typed_zero_temperature_is_read_where_a_text_zero_is_a_missing_marker():
    assert _conditions(2.5, 0, missing=("0",)) == (2.5, _celsius(0.0))
    assert _conditions("0", "0", missing=("0",)) == (None, None)


def test_a_typed_zero_volume_refuses_where_a_text_zero_is_a_missing_marker():
    code, context = _refusal(*_condition_sheet(0, 4, missing=("0",)))

    assert (code, context["cell"]) == ("sample_volume_invalid", "'Vessel 1'!D2")


@pytest.mark.parametrize(
    ("volume", "storage", "cell", "field"),
    [
        (Cell(0.025, PERCENT_HUNDREDTHS), 4, "'Vessel 1'!D2", "sample_volume"),
        (2.5, Cell(0.04, PERCENT_HUNDREDTHS), "'Vessel 1'!E2", "sample_storage"),
    ],
)
def test_a_typed_volume_or_temperature_whose_format_scales_its_display_refuses(
    volume, storage, cell, field
):
    code, context = _refusal(*_condition_sheet(volume, storage))

    assert (code, context["cell"], context["field"], context["format"]) == (
        "layout_display_scaled",
        cell,
        field,
        "0.00%",
    )


@pytest.mark.parametrize(
    ("cell", "label"),
    [("room temperature", "room temperature"), (-80, "-80"), (4.5, "4.5"), (Cell(4, PERCENT), "4")],
)
def test_a_storage_label_cell_is_its_text_whatever_its_type(cell, label):
    assert _conditions("2,5", cell, LABEL, decimal=",") == (2.5, {"label": label})


def test_a_storage_label_number_matching_a_missing_marker_stays_missing():
    assert _conditions(2.5, 0, LABEL, missing=("0",)) == (2.5, None)


def test_nondetects_stay_in_the_sample_report_without_becoming_zero():
    data = b"Sample,Time (h),Glucose (g/L),Lactate (g/L)\nS1,0,n.d.,1\nS2,1,<LOD,2\nS3,2,0.1,3\n"
    layout = _samples(
        ["Sample", "Time (h)", "Glucose (g/L)", "Lactate (g/L)"],
        [SAMPLE_CODE, HOURS, analyte("glucose"), analyte("lactate_conc")],
    )
    assay = read_samples(data, layout, timezone=None)
    assert [row.value for row in assay.rows] == [None, 1, None, 2, 0.1, 3]
    (group,) = assay.omissions
    assert [(item["cell"], item["text"]) for item in group["items"]] == [
        ("R2C3", "n.d."),
        ("R3C3", "<LOD"),
    ]


def test_early_non_detects_count_as_read_and_declared_markers_take_priority():
    data = b"Sample,Time (h),Glucose (g/L)\nA,0,n.d.\nB,1,n.d.\nC,2,0.9\n"
    for missing in [(), ("n.d.",)]:
        layout = _samples(
            ["Sample", "Time (h)", "Glucose (g/L)"],
            [SAMPLE_CODE, HOURS, analyte("glucose")],
            missing=missing,
        )
        assay = read_samples(data, layout, timezone=None)
        assert [r.value for r in assay.rows] == [None, None, 0.9]
        (group,) = assay.omissions
        assert group["count"] == 2
        assert group["reason"] == ("Missing value" if missing else "Not detected")
