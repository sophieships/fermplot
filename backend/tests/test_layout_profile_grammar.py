"""Layout profile grammar 1: a closed schema with one canonical JSON form and digest."""

import hashlib
import json
from typing import get_args

import pytest

from app.core.layout_profile.columns import TimestampFormat
from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import canonical_json, parse_profile, profile_digest
from app.core.layout_profile.refusal import LayoutRefusal
from tests.layout_profile_fixtures import (
    HOURS,
    SAMPLE_CODE,
    SERIES_KEY,
    TAG,
    analyte,
    document,
    labelled,
    timestamp,
    value,
)

TIDY = document(["Time (h)", "Temperature (°C)"], [HOURS, value()])
STORED = (
    '{"columns":[{"role":"time","time":{"kind":"elapsed","unit":"h"}},{"role":"series_key"},'
    '{"role":"value","time_column":0},{"reason":"comment","role":"unread"}],'
    '"container":{"header_rows":1,"kind":"workbook","sheet":"Vessel 1"},"grammar_version":1,'
    '"header":{"find":["Time (h)","Vessel","pH","Note"]},"number":{"decimal":".","missing":["-"]},'
    '"series":{"select":"R1"},"shape":"wide","target":"timeseries","units":"none"}'
)
NOV_1 = "2026-11-01T"
TIMESTAMP_EXAMPLES = {
    "day_first": ("01/11/26 1:05 PM", f"{NOV_1}13:05:00+00:00"),
    "month_first": ("11-01-26 12:05 AM", f"{NOV_1}00:05:00+00:00"),
    "year_first": ("2026/11/01 13:05", f"{NOV_1}13:05:00+00:00"),
    "unix_s": ("1767139200", "2025-12-31T00:00:00+00:00"),
    "unix_ms": ("1767139200123", "2025-12-31T00:00:00.123000+00:00"),
    "excel_1900": ("25569.5", "1970-01-01T12:00:00+00:00"),
    "excel_1904": ("24107.5", "1970-01-01T12:00:00+00:00"),
    "iso8601": ("2026-11-01T13:05:09.5+01:00", f"{NOV_1}12:05:09.500000+00:00"),
    "dd.mm.yyyy hh:mm:ss": ("1.11.2026 13:05:09.25", f"{NOV_1}13:05:09.250000+00:00"),
    "mm/dd/yyyy hh:mm:ss am/pm": ("11/1/2026 12:05:09 AM", f"{NOV_1}00:05:09+00:00"),
    "mm/dd/yyyy hh:mm": ("11/1/2026 13:05", f"{NOV_1}13:05:00+00:00"),
}


def _refused(changed):
    with pytest.raises(LayoutRefusal) as caught:
        parse_profile(json.dumps(changed))
    assert caught.value.code == "layout_profile_invalid"
    return caught.value.context


def _with(**fields):
    return {**TIDY, **fields}


@pytest.mark.parametrize(
    ("changed", "loc"),
    [
        (_with(header={"find": ["Time (h)", "Temperature\x00"]}), "header.find"),
        (_with(number={"decimal": ".", "missing": ["n/a\x00"]}), "number.missing"),
        (
            document(
                ["Time (h)", "Sample", "Glucose"],
                [HOURS, SAMPLE_CODE, analyte("glucose\x00", "g/L")],
                target="samples",
                units="none",
            ),
            "columns.2.analyte.metric",
        ),
        (_with(unread_rows={"column": 1, "texts": ["Feed\x00"]}), "unread_rows.texts"),
    ],
    ids=["header", "missing", "analyte", "unread"],
)
def test_a_nul_character_in_any_text_refuses_and_names_its_field(changed, loc):
    (problem,) = _refused(changed)["problems"]

    assert problem == {"loc": loc, "message": "Value error, must not contain a NUL character"}


@pytest.mark.parametrize(
    "changed",
    [
        _with(extra=1),
        _with(
            container={"kind": "delimited", "encoding": "utf-8", "delimiter": "comma", "quote": '"'}
        ),
        _with(grammar_version=2),
        _with(grammar_version=True),
        _with(grammar_version="1"),
        _with(target="trends"),
        _with(container={"kind": "delimited", "encoding": "utf-32", "delimiter": "comma"}),
        _with(container={"kind": "delimited", "encoding": "utf-8", "delimiter": ":"}),
        _with(
            columns=[{"role": "time", "time": {"kind": "timestamp", "format": "%d.%m.%Y"}}, value()]
        ),
        _with(columns=[{"role": "time", "time": {"kind": "elapsed", "unit": "week"}}, value()]),
        _with(columns=[HOURS, {"role": "unread", "reason": "noise"}]),
        _with(columns=[HOURS, {"role": "value", "time_column": "0"}]),
        _with(columns=[HOURS, {"role": "pattern", "regex": ".*"}]),
        {key: item for key, item in TIDY.items() if key != "number"},
        _with(container={"kind": "workbook", "sheet": "Vessel 1"}),
        _with(container={"kind": "workbook", "sheet": "", "header_rows": 1}),
        _with(container={"kind": "workbook", "sheet": "x" * 32, "header_rows": 1}),
        _with(container={"kind": "workbook", "sheet": "Vessel 1", "header_rows": 3}),
        _with(container={"kind": "workbook", "sheet": "S", "header_rows": 1, "encoding": "utf-8"}),
    ],
)
def test_a_document_outside_the_closed_schema_is_refused(changed):
    context = _refused(changed)

    assert context["problem_count"] >= 1


@pytest.mark.parametrize(
    "changed",
    [
        _with(columns=[HOURS]),
        _with(columns=[value(1), value(0)]),
        _with(columns=[HOURS, value(1)]),
        _with(columns=[HOURS, value(5)]),
        _with(header={"find": ["t", "Time (h)", "v"]}, columns=[timestamp(), HOURS, value(1)]),
        _with(header={"find": ["Time (h) ", "T"]}),
        _with(header={"find": ["Time (h)", ""]}),
        _with(header={"find": ["Time (h)", "T", "T"]}, columns=[HOURS, value(), value()]),
        _with(header={"find": []}, columns=[]),
        _with(header={"find": ["Time (h)", "T", "tag"]}, columns=[HOURS, value(), TAG]),
        _with(series={"select": "V1"}),
        _with(series={"select": " V1"}),
        _with(header={"find": ["Time (h)", "V", "W"]}, columns=[HOURS, SERIES_KEY, SERIES_KEY]),
        _with(
            header={"find": ["t", "tag", "v"]},
            columns=[timestamp(), value(), value()],
            shape="long",
        ),
        _with(
            header={"find": ["t", "v"]}, columns=[timestamp(), value()], shape="long", units="none"
        ),
        _with(
            header={"find": ["t", "tag", "v"]}, columns=[timestamp(), TAG, value()], shape="long"
        ),
        _with(number={"decimal": ".", "missing": ["-999", " -999"]}),
        _with(number={"decimal": ".", "missing": ["NaN!", "nan!"]}),
        _with(number={"decimal": ".", "missing": [""]}),
    ],
)
def test_roles_that_do_not_fit_the_header_or_shape_are_refused(changed):
    _refused(changed)


def test_a_blank_header_cell_is_read_only_as_unread():
    unread = parse_profile(
        json.dumps(
            _with(
                header={"find": ["Time (h)", "T", ""]},
                columns=[HOURS, value(), {"role": "unread", "reason": "other"}],
            )
        )
    )

    result = execute(b"Time (h),T,\n0,1,\n", unread, timezone=None)

    assert [record["value_numeric"] for record in result["raw_records"]] == [1.0]


def test_the_canonical_form_ignores_key_order_and_spelled_out_defaults():
    spelled = parse_profile(json.dumps(TIDY, sort_keys=True))
    shuffled = dict(reversed(list(TIDY.items())))
    shuffled.pop("series")
    shuffled["number"] = {"decimal": "."}

    assert canonical_json(parse_profile(json.dumps(shuffled))) == canonical_json(spelled)
    assert profile_digest(parse_profile(json.dumps(shuffled))) == profile_digest(spelled)


def test_the_canonical_form_is_sorted_compact_json_that_keeps_non_ascii():
    text = canonical_json(parse_profile(json.dumps(TIDY)))

    assert text == json.dumps(
        json.loads(text), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    assert "Temperature (°C)" in text


def test_the_canonical_form_reads_back_to_the_same_profile():
    layout = parse_profile(json.dumps(TIDY))

    assert parse_profile(canonical_json(layout)) == layout


def test_a_stored_profile_without_series_labels_reads_back_to_its_own_bytes():
    layout = parse_profile(STORED)

    assert canonical_json(layout) == STORED
    assert profile_digest(layout) == hashlib.sha256(STORED.encode()).hexdigest()


def test_a_profile_with_series_labels_reads_back_to_itself_under_another_digest():
    columns = [HOURS, labelled("R1"), labelled("R2")]
    find = ["Time (h)", "pH R1", "pH R2"]
    labels = parse_profile(json.dumps(document(find, columns, series="R1")))
    plain = parse_profile(json.dumps(document(find, [HOURS, value(), value()])))

    assert parse_profile(canonical_json(labels)) == labels
    assert profile_digest(labels) != profile_digest(plain)


def test_the_digest_is_the_sha256_of_the_canonical_form():
    layout = parse_profile(json.dumps(TIDY))

    assert profile_digest(layout) == hashlib.sha256(canonical_json(layout).encode()).hexdigest()


def test_a_changed_fact_changes_the_digest():
    point = parse_profile(json.dumps(TIDY))
    comma = parse_profile(json.dumps(_with(number={"decimal": ",", "missing": []})))

    assert profile_digest(point) != profile_digest(comma)


def test_missing_markers_have_one_canonical_order():
    forward = parse_profile(json.dumps(_with(number={"decimal": ".", "missing": ["-999", "ERR"]})))
    backward = parse_profile(json.dumps(_with(number={"decimal": ".", "missing": ["ERR", "-999"]})))

    assert canonical_json(forward) == canonical_json(backward)


@pytest.mark.parametrize("form", get_args(TimestampFormat))
def test_every_enumerated_timestamp_format_reads_its_example(form):
    text, expected = TIMESTAMP_EXAMPLES[form]
    layout = parse_profile(
        json.dumps(document(["t", "v"], [timestamp(form), value()], units="none"))
    )

    result = execute(f"t,v\n{text},1\n".encode(), layout, timezone="UTC")

    assert result["raw_records"][0]["ts_utc"].isoformat() == expected


@pytest.mark.parametrize(
    ("form", "text"),
    [
        ("mm/dd/yyyy hh:mm:ss am/pm", "11/1/2026 13:05:09 PM"),
        ("dd.mm.yyyy hh:mm:ss", "01.11.2026 13:05"),
        ("mm/dd/yyyy hh:mm", "11/1/2026 13:05:09"),
        ("mm/dd/yyyy hh:mm", "11/1/2026 1:05 PM"),
        ("mm/dd/yyyy hh:mm", "11/1/2026 24:05"),
        ("iso8601", "2026-11-01T13:05+24:00"),
    ],
)
def test_a_timestamp_outside_its_format_is_refused(form, text):
    layout = parse_profile(
        json.dumps(document(["t", "v"], [timestamp(form), value()], units="none"))
    )

    result = execute(f"t,v\n{text},1\n".encode(), layout, timezone="UTC")

    assert (result["error_code"], result["error_context"]["value"]) == (
        "timestamp_format_invalid",
        text,
    )


def test_a_date_and_its_clock_may_be_separated_by_several_spaces():
    layout = parse_profile(
        json.dumps(
            document(["t", "v"], [timestamp("mm/dd/yyyy hh:mm:ss am/pm"), value()], units="none")
        )
    )

    result = execute(b"t,v\n2/18/2021  10:28:04 AM,1\n", layout, timezone="UTC")

    assert result["raw_records"][0]["ts_utc"].isoformat() == "2021-02-18T10:28:04+00:00"
