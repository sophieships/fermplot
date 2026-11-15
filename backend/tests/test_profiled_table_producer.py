"""The profiled table producer, and the message each layout refusal gives the job (#2030)."""

import pytest

from app.core.layout_profile.container import MAX_COLUMNS
from app.core.layout_profile.executor import execute
from app.core.profiled_table import PARSER_VERSION, TIMESTAMP_POLICY, profiled_interpretation
from app.core.record_producer_registry import record_producer
from app.core.source_interpretation import SourceInterpretation
from app.services.ingestion_failure_messages import safe_failure_message
from tests.layout_profile_fixtures import HOURS, SERIES_KEY, TAG, profile, timestamp, value

TIDY = profile(["Time (h)", "T"], [HOURS, value()])
STAMP = profile(["timestamp", "T"], [timestamp(), value()])
VESSEL = ["Time (h)", "Vessel", "T"]
LONG_UNITS = profile(
    ["t", "tag", "v", "unit"], [HOURS, TAG, value(), {"role": "unit"}], shape="long", units="none"
)


def _read(tmp_path, data, interpretation):
    path = tmp_path / "export.csv"
    path.write_bytes(data)
    return record_producer(None, interpretation, None, None).parse_to_raw(str(path))


def _refused(tmp_path, data, layout):
    result = _read(tmp_path, data, profiled_interpretation(layout, None))
    assert not result["success"]
    assert result["raw_records"] == []
    return result["error_code"], result["error_context"]


@pytest.mark.parametrize(
    ("data", "unit", "message"),
    [
        (
            b"t,tag,v,unit\n0,DO,50,%\n1,DO,49,mg/L\n",
            "mg/L",
            "Row 3, column 'unit': unit 'mg/L' differs from '%', the unit of 'DO' in row 2.",
        ),
        (
            b"t,tag,v,unit\n0,DO,50,%\n1,DO,49,\n",
            "",
            "Row 3, column 'unit': unit '' differs from '%', the unit of 'DO' in row 2.",
        ),
    ],
)
def test_a_channel_whose_unit_changes_refuses_at_the_unit_cell(tmp_path, data, unit, message):
    code, context = _refused(tmp_path, data, LONG_UNITS)

    assert code == "layout_unit_changed"
    assert (context["row"], context["column"], context["value"], context["first_row"]) == (
        3,
        "unit",
        unit,
        2,
    )
    assert safe_failure_message(code, context) == message


def test_one_unit_per_tag_reads_every_tag(tmp_path):
    result = _read(
        tmp_path,
        b"t,tag,v,unit\n0,DO,50,%\n0,T,37,degC\n1,DO,49,%\n",
        profiled_interpretation(LONG_UNITS, None),
    )

    assert [(r["column_name"], r["unit_raw"]) for r in result["raw_records"]] == [
        ("DO", "%"),
        ("T", "degC"),
        ("DO", "%"),
    ]


@pytest.mark.parametrize(
    ("find", "data", "bound", "limit", "column"),
    [
        (["Time (h)", "x" * 256], b"Time (h)," + b"x" * 256 + b"\n0,1\n", "channel_chars", 255, 1),
        (VESSEL[::2], b"Time (h),T\n" + b"0" * 101 + b",1\n", "time_chars", 100, 0),
        (VESSEL[::2], b"Time (h),T\n0," + b"0" * 500 + b"1\n", "value_chars", 500, 1),
    ],
)
def test_a_cell_wider_than_its_stored_column_refuses(tmp_path, find, data, bound, limit, column):
    code, context = _refused(tmp_path, data, profile(find, [HOURS, value()], units="none"))

    assert code == "layout_bound_exceeded"
    assert (context["bound"], context["limit"], context["row"], context["column_position"]) == (
        bound,
        limit,
        2,
        column,
    )
    assert safe_failure_message(code, context).endswith(f"is longer than {limit} characters.")


def test_stored_options_that_are_not_a_profile_cannot_be_reproduced(tmp_path):
    stored = SourceInterpretation(
        kind="timeseries",
        timezone=None,
        timestamp_policy=TIMESTAMP_POLICY,
        parser_version=PARSER_VERSION,
        options='{"grammar_version": 2}',
    )

    result = _read(tmp_path, b"Time (h),T\n0,1\n", stored)

    assert result["error_code"] == "source_interpretation_unsupported"


MESSAGE_CASES = [
    (b"Time (h),T\n0,1\n1,abc\n", TIDY, "Row 3, column 'T': 'abc' is not a number."),
    (
        b"t,v\n0,1\nx,2\n",
        profile(
            ["t", "v"],
            [{"role": "time", "time": {"kind": "elapsed", "unit": "min"}}, value()],
            units="none",
        ),
        "Row 3, column 't': 'x' is not a number of min.",
    ),
    (
        b"Time (h),T\nnan,\n,2\n",
        TIDY,
        "Row 3, column 'Time (h)' has no time for the reading in column 'T'.",
    ),
    (
        b"Time (h),T\n0,1\n2,2\n1,3\n",
        TIDY,
        "Row 4, column 'Time (h)': time '1' is earlier than '2' in row 3.",
    ),
    (
        b"timestamp,T\n2026-11-01T13:00:00Z,1\n2026-11-01T13:00:00Z,2\n",
        STAMP,
        "Row 3, column 'T': a second reading of 'T' at 2026-11-01T13:00:00+00:00, after row 2.",
    ),
    (
        b"t,v\n2026-11-01 13:00:00,1\n",
        profile(["t", "v"], [timestamp("dd.mm.yyyy hh:mm:ss"), value()], units="none"),
        (
            "Row 2, column 't': timestamp '2026-11-01 13:00:00' does not match the declared "
            "format 'dd.mm.yyyy hh:mm:ss'."
        ),
    ),
    (
        b"t,v\n0,1\n",
        profile(["t", "v"], [{"role": "time", "time": {"kind": "elapsed_hms"}}, value()]),
        "Row 2, column 't': '0' is not elapsed time written h:mm:ss.",
    ),
    (
        b"Time (h),Vessel,T\n0,A,1\n1,B,2\n",
        profile(VESSEL, [HOURS, {"role": "identifier"}, value()]),
        "Row 3, column 'Vessel': 'B' differs from 'A' in row 2.",
    ),
    (
        b"Time (h),Vessel,T\n0,V1,1\n0,V2,2\n",
        profile(VESSEL, [HOURS, SERIES_KEY, value()]),
        (
            "Row 3, column 'Vessel': series 'V2' follows series 'V1' from row 2, and the "
            "layout profile selects none."
        ),
    ),
    (
        b"Time (h),Vessel,T\n0,V1,1\n1,,2\n",
        profile(VESSEL, [HOURS, SERIES_KEY, value()], series="V1"),
        "Row 3, column 'Vessel' has no series key.",
    ),
    (b"t,tag,v,unit\n0, ,1,%\n", LONG_UNITS, "Row 2, column 'tag' has no channel tag."),
    (
        b"a,b\n0,1\n",
        TIDY,
        "No row of the file matches the layout profile's header of 2 cells, starting 'Time (h)'.",
    ),
    (
        b"Time (h),T,X\n0,1,2\n",
        TIDY,
        "Row 1 has the layout profile's header, then cell 3 'X', which the profile does not name.",
    ),
    (b"Time (h),T\n0,\xff\n", TIDY, "The file does not decode as utf-8 at byte 13."),
    (b"Time (h),T\n0,1,2\n", TIDY, "Row 2 has 3 cells, but the header has 2."),
    (b'Time (h),T\n0,"1"x\n', TIDY, "Row 2 could not be split into cells."),
    (
        b'Time (h),T\n0,"1\n2"\n',
        TIDY,
        "Row 2 has a quoted cell that continues onto the next line.",
    ),
    (
        b"Time (h),T\n" + b"," * MAX_COLUMNS + b"\n",
        TIDY,
        f"Row 2 has {MAX_COLUMNS + 1} cells, over the limit of {MAX_COLUMNS}.",
    ),
]


@pytest.mark.parametrize(("data", "layout", "message"), MESSAGE_CASES)
def test_a_layout_refusal_tells_the_job_which_cell_or_row_to_fix(data, layout, message):
    result = execute(data, layout, timezone=None)

    assert safe_failure_message(result["error_code"], result["error_context"]) == message
