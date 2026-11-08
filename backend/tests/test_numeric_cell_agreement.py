"""Every CSV ingestion parser reads the same numeric cell the same way (#1344)."""

import pytest

from app.core.ambr.history import classify_value
from app.core.csv_processor import CSVProcessor
from app.models.domain import ValueCondition
from app.services.assay_csv import AssayCSVError, parse_assay_csv
from tests.test_screening_csv import CULTURE_HEADER, codes, parse

MISSING = "missing"
NON_FINITE = "non_finite"
NOT_NUMERIC = "not_numeric"

CELLS = [
    ("NaN", MISSING),
    ("nan", MISSING),
    ("NA", MISSING),
    ("N/A", MISSING),
    ("", MISSING),
    ("inf", NON_FINITE),
    ("-inf", NON_FINITE),
    ("1_000", NOT_NUMERIC),
    ("1e3", 1000.0),
    (" 2.5 ", 2.5),
    ("1,5", NOT_NUMERIC),
]


def _quoted(cell):
    return '"' + cell + '"'


def _time_series(cell, write_csv):
    result = CSVProcessor(db=None, require_db=False).parse_to_raw(
        write_csv(f"Time (h),OD 600\n0,0.1\n1,{_quoted(cell)}\n")
    )
    if not result["success"]:
        assert result["error_context"]["column"] == "OD 600"
        return {"non_finite_value": NON_FINITE}[result["error_code"]]
    if len(result["raw_records"]) == 2:
        return result["raw_records"][1]["value_numeric"]
    assert result["metadata"]["skipped_non_numeric"] == 1
    [skipped] = result["metadata"]["skipped_values"]
    assert skipped["value"] == cell
    return skipped["reason"]


def _assay(cell, write_csv):
    path = write_csv(
        f"sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,{_quoted(cell)},g/L\n"
    )
    try:
        [row] = parse_assay_csv(path)
    except AssayCSVError as exc:
        assert exc.context["row"] == 2
        assert exc.context["field"] == "value"
        assert exc.context["value"] == cell
        return exc.context["reason"]
    return row.value


SCREENING_CODES = {
    "value_missing": MISSING,
    "value_nonfinite": NON_FINITE,
    "value_not_numeric": NOT_NUMERIC,
}


def _screening(cell):
    manifest = parse(CULTURE_HEADER + f"P1,A1,S-1,{_quoted(cell)}\n")
    if manifest.rows:
        return manifest.rows[0].observations[0].value
    if codes(manifest) == ["row_without_observation"]:
        return MISSING
    assert manifest.problems[0].value == cell.strip()
    return SCREENING_CODES[manifest.problems[0].code]


@pytest.mark.parametrize(("cell", "expected"), CELLS)
def test_every_parser_reads_the_cell_the_same_way(cell, expected, write_csv):
    assert {
        "time_series": _time_series(cell, write_csv),
        "assay": _assay(cell, write_csv),
        "screening": _screening(cell),
    } == dict.fromkeys(("time_series", "assay", "screening"), expected)


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("NaN", (ValueCondition.NAN, None)),
        ("Infinity", (ValueCondition.POS_INF, None)),
        ("-Infinity", (ValueCondition.NEG_INF, None)),
        ("", (ValueCondition.BLANK, None)),
        ("1e3", (ValueCondition.FINITE, 1000.0)),
        ("-.5", (ValueCondition.FINITE, -0.5)),
        ("nan", None),
        ("inf", None),
        ("NA", None),
        ("1_000", None),
        (" 2.5 ", None),
        ("1e999", None),
    ],
)
def test_ambr_keeps_its_own_value_grammar(token, expected):
    assert classify_value(token) == expected
