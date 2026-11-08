from unittest.mock import MagicMock

import pandas as pd
import pytest

from app.core.csv_processor import CSVProcessor
from app.services.metric_resolver import ResolveResult


def test_auto_create_adds_alternative_names():
    processor = CSVProcessor(db=MagicMock(), require_db=True)
    processor.resolver = MagicMock()
    processor.resolver.resolve.return_value = ResolveResult(
        metric=None,
        confidence=0.0,
        candidates=[],
    )

    code, status, _ = processor.resolve_variable("Temperature (°C)")

    assert status == "auto_created"
    assert code == "temperature"

    processor.db.add.assert_called_once()
    processor.db.flush.assert_called_once()

    added_metric = processor.db.add.call_args[0][0]
    assert "Temperature (°C)" in added_metric.alternative_names
    assert "Temperature" in added_metric.alternative_names
    assert added_metric.method is None
    assert added_metric.basis is None
    assert added_metric.wavelength is None
    assert added_metric.assay_type is None


def test_workspace_resolution_keeps_unknown_metric_private():
    processor = CSVProcessor(
        db=MagicMock(),
        require_db=True,
        allow_metric_creation=False,
    )
    processor.resolver = MagicMock()
    processor.resolver.resolve.return_value = ResolveResult(
        metric=None,
        confidence=0.0,
        candidates=[],
    )

    code, status, candidates = processor.resolve_variable("Private Signal (AU)")

    assert (code, status, candidates) == ("private_signal", "unresolved", None)
    processor.db.add.assert_not_called()
    processor.db.flush.assert_not_called()


def test_workspace_resolution_keeps_punctuation_header_for_review():
    processor = CSVProcessor(
        db=MagicMock(),
        require_db=True,
        allow_metric_creation=False,
    )
    processor.resolver = MagicMock()
    processor.resolver.resolve.return_value = ResolveResult(
        metric=None,
        confidence=0.0,
        candidates=[],
    )

    code, status, candidates = processor.resolve_variable("!!!")

    assert code == "unknown_9a7b006d"
    assert (status, candidates) == ("unresolved", None)
    processor.db.add.assert_not_called()


@pytest.mark.parametrize(
    ("column_name", "review_code"), [("Glucose", "glucose"), ("(kg)", "unknown_8898ce5d")]
)
def test_ambiguous_resolution_uses_review_code_instead_of_existing_candidate(
    column_name, review_code
):
    processor = CSVProcessor(db=MagicMock(), require_db=True)
    processor.resolver = MagicMock()

    candidate_a = MagicMock()
    candidate_a.code = "glucose_method_hplc"
    candidate_b = MagicMock()
    candidate_b.code = "glucose_method_enzymatic"
    processor.resolver.resolve.return_value = ResolveResult(
        metric=None,
        confidence=100.0,
        candidates=[(candidate_a, 100.0), (candidate_b, 100.0)],
    )

    code, status, candidates = processor.resolve_variable(column_name)

    assert status == "ambiguous"
    assert code == review_code
    assert candidates == ["glucose_method_hplc", "glucose_method_enzymatic"]


@pytest.mark.parametrize(
    ("column_name", "unit", "code"),
    [
        ("pH [pH]", "pH", "ph"),
        ("OD600 [AU]", "AU", "od600"),
        ("Glucose (g/L)", "g/L", "glucose"),
        ("Foam", None, "foam"),
    ],
)
def test_bracketed_units_parse_like_parenthesised_ones(column_name, unit, code):
    processor = CSVProcessor(db=MagicMock(), require_db=True, allow_metric_creation=False)
    processor.resolver = MagicMock()
    processor.resolver.resolve.return_value = ResolveResult()

    assert processor.extract_unit(column_name) == unit
    assert processor.resolve_variable(column_name) == (code, "unresolved", None)


@pytest.mark.parametrize(
    ("confidence", "expected"),
    [(100.0, ("glucose", "resolved", None)), (93.3, ("glucose", "fuzzy", ["glucose"]))],
)
def test_only_an_exact_match_resolves(confidence, expected):
    processor = CSVProcessor(db=MagicMock(), require_db=True, allow_metric_creation=False)
    processor.resolver = MagicMock()
    glucose = MagicMock()
    glucose.code = "glucose"
    processor.resolver.resolve.return_value = ResolveResult(
        metric=glucose, confidence=confidence, candidates=[(glucose, confidence)]
    )

    assert processor.resolve_variable("Glucosee (mg/L)") == expected


def test_empty_standardized_name_returns_fallback():
    processor = CSVProcessor(db=MagicMock(), require_db=True)
    processor.resolver = MagicMock()
    processor.resolver.resolve.return_value = ResolveResult(
        metric=None,
        confidence=0.0,
        candidates=[],
    )

    code, status, _ = processor.resolve_variable("(kg)")

    assert status == "fallback"
    assert code == "unknown_8898ce5d"
    processor.db.add.assert_not_called()


def test_integrity_error_recovery_on_concurrent_create():
    from sqlalchemy.exc import IntegrityError

    processor = CSVProcessor(db=MagicMock(), require_db=True)
    processor.resolver = MagicMock()
    processor.resolver.resolve.return_value = ResolveResult(
        metric=None,
        confidence=0.0,
        candidates=[],
    )

    nested_ctx = MagicMock()
    nested_ctx.__enter__ = MagicMock(return_value=nested_ctx)
    nested_ctx.__exit__ = MagicMock(return_value=False)
    processor.db.begin_nested.return_value = nested_ctx
    processor.db.flush.side_effect = IntegrityError(
        "duplicate key", None, Exception("unique constraint")
    )

    existing_metric = MagicMock()
    existing_metric.code = "temperature"
    processor.db.query.return_value.filter.return_value.first.return_value = existing_metric

    code, status, _ = processor.resolve_variable("Temperature (C)")

    assert status == "resolved"
    assert code == "temperature"
    processor.db.begin_nested.assert_called_once()


def test_identify_time_groups_kinds():
    df = pd.DataFrame(
        {
            "Time (h)": ["0.0", "1.0"],
            "A": ["1.0", "2.0"],
            "Timestamp": ["2025-01-01T08:00:00Z", "2025-01-01T09:00:00Z"],
            "B": ["3.0", "4.0"],
        }
    )
    proc = CSVProcessor()
    groups = proc._identify_time_groups(df)
    kinds = {g["kind"] for g in groups.values()}
    assert kinds == {"hours", "timestamp"}


def test_non_unique_integrity_error_is_reraised():
    from sqlalchemy.exc import IntegrityError

    processor = CSVProcessor(db=MagicMock(), require_db=True)
    processor.resolver = MagicMock()
    processor.resolver.resolve.return_value = ResolveResult(
        metric=None,
        confidence=0.0,
        candidates=[],
    )

    nested_ctx = MagicMock()
    nested_ctx.__enter__ = MagicMock(return_value=nested_ctx)
    nested_ctx.__exit__ = MagicMock(return_value=False)
    processor.db.begin_nested.return_value = nested_ctx
    processor.db.flush.side_effect = IntegrityError(
        "foreign key violation", None, Exception("fk constraint")
    )

    with pytest.raises(IntegrityError):
        processor.resolve_variable("Temperature (C)")

    processor.db.begin_nested.assert_called_once()


def test_require_db_raises_runtime_error():
    processor = CSVProcessor(db=None, require_db=True)

    with pytest.raises(RuntimeError, match="Database session required"):
        processor.resolve_variable("Any Column")


NON_FINITE_CELLS = ["inf", "-inf", "Infinity", "-Infinity", "1e999", "1e309"]


def test_parse_to_raw_preserves_source_value_text(write_csv):
    path = write_csv(
        "Time (h),OD 600\n0,0.10\n1,1e-3\n2,+5\n3,1E3\n",
    )

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is True
    assert [record["value_raw"] for record in result["raw_records"]] == [
        "0.10",
        "1e-3",
        "+5",
        "1E3",
    ]
    assert [record["value_numeric"] for record in result["raw_records"]] == [
        0.1,
        0.001,
        5.0,
        1000.0,
    ]


def test_parse_to_raw_preserves_source_time_text(write_csv):
    path = write_csv(
        "Time (h),OD 600\n0,1\n0.50,2\n1e0,3\n+2,4\n",
    )

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is True
    assert [record["time_raw"] for record in result["raw_records"]] == [
        "0",
        "0.50",
        "1e0",
        "+2",
    ]
    assert [record["time_hours"] for record in result["raw_records"]] == [0.0, 0.5, 1.0, 2.0]


def test_parse_to_raw_preserves_source_timestamp_text(write_csv):
    path = write_csv(
        "Timestamp,OD 600\n2025-01-01T00:00:00Z,1\n2025-01-01 01:00:00+00:00,2\n",
    )

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is True
    assert [record["time_raw"] for record in result["raw_records"]] == [
        "2025-01-01T00:00:00Z",
        "2025-01-01 01:00:00+00:00",
    ]
    assert [record["time_hours"] for record in result["raw_records"]] == [0.0, 1.0]


@pytest.mark.parametrize("bad_value", NON_FINITE_CELLS)
def test_parse_to_raw_rejects_non_finite_value(write_csv, bad_value):
    path = write_csv(f"Time (h),OD 600\n0.0,0.1\n1.0,{bad_value}\n")

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is False
    assert result["error_code"] == "non_finite_value"
    assert "must be a finite number" in result["error"]
    assert result["error_context"] == {
        "row": 2,
        "row_index": 1,
        "column": "OD 600",
        "field": "value",
    }
    assert result["raw_records"] == []


@pytest.mark.parametrize(
    ("csv_text", "context"),
    [
        (
            "Time (h),OD 600\n0.0,0.1,7\n1.0,0.2,9\n",
            {"failure": "extra_fields", "header_fields": 2},
        ),
        ("Time (h),OD 600\n0.0,0.1\n1.0,0.2,9,8\n", {"failure": "tokenize", "line": 3}),
    ],
)
def test_parse_to_raw_names_where_a_malformed_file_fails(write_csv, csv_text, context):
    result = CSVProcessor(db=None, require_db=False).parse_to_raw(write_csv(csv_text))

    assert result["success"] is False
    assert result["error_code"] == "csv_parse_invalid"
    assert result["error_context"] == context
    assert result["raw_records"] == []


@pytest.mark.parametrize("bad_time", NON_FINITE_CELLS)
def test_parse_to_raw_rejects_non_finite_time(write_csv, bad_time):
    path = write_csv(f"Time (h),OD 600\n0.0,0.1\n{bad_time},0.5\n")

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is False
    assert result["error_code"] == "non_finite_value"
    assert result["error_context"]["field"] == "time_hours"
    assert result["error_context"]["column"] == "Time (h)"
    assert result["error_context"]["row"] == 2


def test_parse_to_raw_counts_nan_text_as_a_missing_cell(write_csv):
    path = write_csv("Time (h),OD 600\n0.0,0.1\n1.0,nan\n2.0,0.3\n")

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is True
    assert [record["value_numeric"] for record in result["raw_records"]] == [0.1, 0.3]
    assert result["metadata"]["skipped_non_numeric"] == 1
    assert result["metadata"]["skipped_values"][0]["reason"] == "missing"


def test_parse_to_raw_still_skips_unparseable_text(write_csv):
    path = write_csv("Time (h),OD 600\n0.0,0.1\n1.0,sensor fault\n2.0,0.3\n")

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is True
    assert result["metadata"]["skipped_non_numeric"] == 1
    assert result["metadata"]["skipped_values"] == [
        {
            "row": 2,
            "row_index": 1,
            "column": "OD 600",
            "field": "value",
            "value": "sensor fault",
            "reason": "not_numeric",
        }
    ]
    assert [record["value_numeric"] for record in result["raw_records"]] == [0.1, 0.3]


def test_parse_to_raw_reports_at_most_twenty_skipped_values(write_csv):
    rows = "".join(f"{index}.0,fault-{index}\n" for index in range(25))
    path = write_csv(f"Time (h),OD 600\n{rows}")

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["metadata"]["skipped_non_numeric"] == 25
    assert [entry["value"] for entry in result["metadata"]["skipped_values"]] == [
        f"fault-{index}" for index in range(20)
    ]


@pytest.mark.parametrize("origin_kind", [None, "derived", "declared"])
@pytest.mark.parametrize("mixed", [False, True])
def test_relative_projection_requires_a_declared_entirely_relative_source(
    tmp_path, origin_kind, mixed
):
    from datetime import UTC, datetime

    origin = datetime(2025, 1, 1, tzinfo=UTC)
    path = tmp_path / "relative.csv"
    path.write_text(
        "Time (h),OD 600,Timestamp,Temperature (C)\n"
        "0.5,0.10,2025-01-01T01:00:00Z,30\n"
        if mixed else "Time (h),OD 600\n0.5,0.10\n"
    )
    processor = CSVProcessor(
        db=None, require_db=False, origin_ts_utc=origin if origin_kind else None,
        origin_kind=origin_kind,
    )
    result = processor.parse_to_raw(str(path))
    assert result["success"] is True
    relative = next(row for row in result["raw_records"] if row["time_hours"] == 0.5)
    projected = origin_kind == "declared" and not mixed
    assert relative["ts_utc"] == (datetime(2025, 1, 1, 0, 30, tzinfo=UTC) if projected else None)
    assert relative.get("time_source", "export") == ("projected" if projected else "export")
    assert relative["coordinate_frame"] == "source_relative"
    assert result["metadata"]["origin_provenance"] == (None if mixed else "relative_frame")


def test_relative_projection_uses_elapsed_utc_across_dst(tmp_path):
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    path = tmp_path / "relative-dst.csv"
    path.write_text("Time (h),OD 600\n2,0.10\n")
    processor = CSVProcessor(
        db=None, require_db=False, origin_kind="declared",
        origin_ts_utc=datetime(2025, 11, 2, 0, 30, tzinfo=ZoneInfo("America/Los_Angeles")),
    )
    result = processor.parse_to_raw(str(path))
    assert result["success"] is True
    assert result["raw_records"][0]["ts_utc"] == datetime(2025, 11, 2, 9, 30, tzinfo=UTC)


MIXED_SPARSE_CSV = (
    "Time (h),OD 600,OD 600,Timestamp,pH,Temperature (C)\n"
    "0,0.10,,2025-01-01T00:00:00Z,7.0,30\n"
    "0.5,,1.5,,,\n"
    ",0.30,2.5,2025-01-01T01:30:00+01:00,nan,31\n"
    "1.5,sensor fault,{late_od},2025-01-01T01:00:00Z,6.9,\n"
)


def test_parse_to_raw_keeps_source_positions_across_gaps_and_duplicate_headers(write_csv):
    path = write_csv(MIXED_SPARSE_CSV.format(late_od="3.5"))

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is True
    assert [
        (
            record["column_name"],
            record["column_position"],
            record["time_column_position"],
            record["row_index"],
            record["time_raw"],
            record["value_raw"],
            record["time_hours"],
        )
        for record in result["raw_records"]
    ] == [
        ("OD 600", 1, 0, 0, "0", "0.10", 0.0),
        ("OD 600.1", 2, 0, 1, "0.5", "1.5", 0.5),
        ("OD 600.1", 2, 0, 3, "1.5", "3.5", 1.5),
        ("pH", 4, 3, 0, "2025-01-01T00:00:00Z", "7.0", 0.0),
        ("pH", 4, 3, 3, "2025-01-01T01:00:00Z", "6.9", 1.0),
        ("Temperature (C)", 5, 3, 0, "2025-01-01T00:00:00Z", "30", 0.0),
        ("Temperature (C)", 5, 3, 2, "2025-01-01T01:30:00+01:00", "31", 0.5),
    ]
    assert [
        (entry["row_index"], entry["column"], entry["field"], entry["value"], entry["reason"])
        for entry in result["metadata"]["skipped_values"]
    ] == [
        (1, "OD 600", "value", "", "missing"),
        (2, "Time (h)", "time_hours", "", "missing"),
        (3, "OD 600", "value", "sensor fault", "not_numeric"),
        (0, "OD 600.1", "value", "", "missing"),
        (2, "Time (h)", "time_hours", "", "missing"),
        (2, "pH", "value", "nan", "missing"),
        (3, "Temperature (C)", "value", "", "missing"),
    ]
    assert result["metadata"]["skipped_non_numeric"] == 5
    assert result["metadata"]["skipped_time_parsing"] == 2


def test_parse_to_raw_names_the_source_row_of_a_non_finite_cell_after_gaps(write_csv):
    path = write_csv(MIXED_SPARSE_CSV.format(late_od="inf"))

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is False
    assert result["error_context"] == {
        "row": 4,
        "row_index": 3,
        "column": "OD 600.1",
        "field": "value",
    }


@pytest.mark.parametrize(
    "body",
    [
        "Timestamp,OD\nx,2025-01-01T00:00:00Z,5\ny,2025-01-01T01:00:00Z,6\n",
        "Time (h),OD\n0,1,5\n0.5,2,6\n1.5,3,7\n",
    ],
)
def test_parse_to_raw_rejects_rows_longer_than_the_header(write_csv, body):
    path = write_csv(body)

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is False
    assert result["error_code"] == "csv_parse_invalid"
    assert result["raw_records"] == []


def test_parse_to_raw_reports_a_numeric_timestamp_as_the_float_pandas_read(write_csv):
    path = write_csv("Timestamp,OD\n2025,1.5\n")

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is False
    assert result["error_code"] == "timestamp_format_invalid"
    assert result["error_context"]["value"] == "2025.0"
