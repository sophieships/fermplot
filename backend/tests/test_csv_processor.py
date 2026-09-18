import logging
from unittest.mock import MagicMock

import pandas as pd
import numpy as np
import pytest

from app.core.csv_processor import CSVProcessor
from app.services.metric_resolver import ResolveResult


def run_processor_on_df(df: pd.DataFrame):
    """Run CSVProcessor on an in-memory DataFrame through the file-path API."""
    import tempfile
    from pathlib import Path

    processor = CSVProcessor(db=None, require_db=False)
    with tempfile.TemporaryDirectory() as tmpdir:
        p = Path(tmpdir) / "test.csv"
        df.to_csv(p, index=False)
        return processor.process_file(str(p))


def test_align_when_time_has_nans():
    df = pd.DataFrame(
        {
            "Time (h)": [0.0, np.nan, 2.0],
            "OD 600": [0.1, 0.5, 1.0],
        }
    )

    result = run_processor_on_df(df)
    assert result["success"] is True
    od_series = [v for v in result["variables"] if v["variable_name"] == "od_600"][0]
    assert od_series["times"] == [0.0, 2.0]
    assert od_series["values"] == [0.1, 1.0]


def test_align_when_value_has_nans():
    df = pd.DataFrame(
        {
            "Time (h)": [0.0, 1.0, 2.0],
            "OD 600": [0.1, np.nan, 1.0],
        }
    )

    result = run_processor_on_df(df)
    assert result["success"] is True
    od_series = [v for v in result["variables"] if v["variable_name"] == "od_600"][0]
    assert od_series["times"] == [0.0, 2.0]
    assert od_series["values"] == [0.1, 1.0]


def test_multiple_time_groups_and_assignment():
    df = pd.DataFrame(
        {
            "Time (h)": [0.0, 1.0, np.nan, np.nan],
            "A": [10.0, np.nan, np.nan, np.nan],
            "Time (h).1": [np.nan, np.nan, 0.2, 0.4],
            "B": [np.nan, np.nan, 5.0, 7.0],
        }
    )

    df.columns = ["Time (h)", "A", "Time (h)", "B"]

    result = run_processor_on_df(df)
    assert result["success"] is True

    assert set(result["unified_time"]) == {0.0, 0.2, 0.4}

    a_series = [v for v in result["variables"] if v["variable_name"] == "a"][0]
    b_series = [v for v in result["variables"] if v["variable_name"] == "b"][0]

    assert a_series["times"] == [0.0]
    assert a_series["values"] == [10.0]
    assert b_series["times"] == [0.2, 0.4]
    assert b_series["values"] == [5.0, 7.0]


def test_units_and_standardized_names():
    df = pd.DataFrame(
        {
            "Time (h)": [0.0, 1.0],
            "Product (kg)": [0.0, 0.5],
            "DO (%)": [100.0, 98.0],
        }
    )

    result = run_processor_on_df(df)
    assert result["success"] is True

    product = [v for v in result["variables"] if v["variable_name"] == "product"][0]
    assert product["unit"] == "kg"

    do_series = [v for v in result["variables"] if v["variable_name"] == "do"][0]
    assert do_series["unit"] == "%"


def test_single_point_time_group():
    df = pd.DataFrame(
        {
            "Time (h)": [3.0],
            "Glucose (g/L)": [7.5],
        }
    )
    result = run_processor_on_df(df)
    assert result["success"] is True
    glucose = [v for v in result["variables"] if v["variable_name"] == "glucose"][0]
    assert glucose["times"] == [3.0]
    assert glucose["values"] == [7.5]


def test_no_time_columns_yields_empty_measurements():
    df = pd.DataFrame(
        {
            "A": [1, 2, 3],
            "B": [4, 5, 6],
        }
    )
    result = run_processor_on_df(df)
    assert result["success"] is True
    assert result["measurements"] == []
    assert result["variables"] == []
    assert result["unified_time"] == []


def test_time_header_case_insensitive_and_numeric_strings():
    df = pd.DataFrame(
        {
            "tImE (H)": ["0", "2"],
            "Dry Cell Weight (g/L)": ["0.1", "0.5"],
        }
    )
    df.columns = ["tImE (H)", "Dry Cell Weight (g/L)"]
    result = run_processor_on_df(df)
    assert result["success"] is True
    dcv = [v for v in result["variables"] if v["variable_name"] == "dry_cell_weight"][0]
    assert dcv["times"] == [0.0, 2.0]
    assert dcv["values"] == [0.1, 0.5]


def test_all_nan_variable_is_ignored():
    df = pd.DataFrame(
        {
            "Time (h)": [0.0, 1.0, 2.0],
            "Glucose (g/L)": [np.nan, np.nan, np.nan],
        }
    )
    result = run_processor_on_df(df)
    assert result["success"] is True
    assert result["variables"] == []


def test_grouping_sorts_times():
    df = pd.DataFrame(
        {
            "Time (h)": [2.0, 0.0, 1.0],
            "OD 600": [2.0, 0.5, 1.2],
        }
    )
    result = run_processor_on_df(df)
    od = [v for v in result["variables"] if v["variable_name"] == "od_600"][0]
    assert od["times"] == [0.0, 1.0, 2.0]
    assert od["values"] == [0.5, 1.2, 2.0]


def test_resolution_status_fallback_without_db():
    df = pd.DataFrame(
        {
            "Time (h)": [0.0, 1.0],
            "OD 600": [0.1, 0.5],
        }
    )
    result = run_processor_on_df(df)
    assert result["success"] is True
    assert set(result["resolution_status"]["fallback"]) == {"OD 600"}


def test_auto_create_adds_alternative_names():
    processor = CSVProcessor(db=MagicMock(), require_db=True)
    processor.resolver = MagicMock()
    processor.resolver.resolve.return_value = ResolveResult(
        metric=None,
        confidence=0.0,
        candidates=[],
    )

    code, status, _ = processor._resolve_variable("Temperature (°C)")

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

    code, status, candidates = processor._resolve_variable("Private Signal (AU)")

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

    code, status, candidates = processor._resolve_variable("!!!")

    assert code.startswith("unknown_")
    assert (status, candidates) == ("unresolved", None)
    processor.db.add.assert_not_called()


def test_ambiguous_resolution_uses_review_code_instead_of_existing_candidate():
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

    code, status, candidates = processor._resolve_variable("Glucose")

    assert status == "ambiguous"
    assert code == "glucose"
    assert candidates == ["glucose_method_hplc", "glucose_method_enzymatic"]


def test_empty_standardized_name_returns_fallback():
    processor = CSVProcessor(db=MagicMock(), require_db=True)
    processor.resolver = MagicMock()
    processor.resolver.resolve.return_value = ResolveResult(
        metric=None,
        confidence=0.0,
        candidates=[],
    )

    code, status, _ = processor._resolve_variable("(kg)")

    assert status == "fallback"
    assert code.startswith("unknown_")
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

    code, status, _ = processor._resolve_variable("Temperature (C)")

    assert status == "resolved"
    assert code == "temperature"
    processor.db.begin_nested.assert_called_once()


def test_sparse_like_example_multi_time_blocks():
    df = pd.DataFrame(
        {
            "Time (h)": [0.0, 4.0, 8.0, np.nan, np.nan],
            "OD 600": [0.13, 0.45, 1.54, np.nan, np.nan],
            "Time (h).1": [np.nan, np.nan, np.nan, 0.28, 0.30],
            "DO (%)": [np.nan, np.nan, np.nan, 99.31, 99.22],
        }
    )
    df.columns = ["Time (h)", "OD 600", "Time (h)", "DO (%)"]

    result = run_processor_on_df(df)
    od = [v for v in result["variables"] if v["variable_name"] == "od_600"][0]
    do = [v for v in result["variables"] if v["variable_name"] == "do"][0]

    assert od["times"] == [0.0, 4.0, 8.0]
    assert od["values"] == [0.13, 0.45, 1.54]
    assert do["times"] == [0.28, 0.3]
    assert do["values"] == [99.31, 99.22]


def test_timestamp_columns_basic():
    df = pd.DataFrame(
        {
            "Timestamp": [
                "2025-01-01T08:00:00Z",
                "2025-01-01T10:00:00Z",
                "2025-01-01T12:30:00Z",
            ],
            "Glucose (g/L)": [13.0, 15.0, 18.0],
        }
    )

    result = run_processor_on_df(df)
    assert result["success"] is True
    glucose = [v for v in result["variables"] if v["variable_name"] == "glucose"][0]
    assert glucose["times"] == [0.0, 2.0, 4.5]
    assert glucose["values"] == [13.0, 15.0, 18.0]


def test_mixed_time_and_timestamp_columns():
    df = pd.DataFrame(
        {
            "Time (h)": [0.0, 4.0],
            "OD 600": [0.2, 0.8],
            "Timestamp": ["2025-01-01T08:00:00Z", "2025-01-01T09:00:00Z"],
            "DO (%)": [100.0, 98.5],
        }
    )

    result = run_processor_on_df(df)
    assert result["success"] is True
    od = [v for v in result["variables"] if v["variable_name"] == "od_600"][0]
    do = [v for v in result["variables"] if v["variable_name"] == "do"][0]

    assert od["times"] == [0.0, 4.0]
    assert od["values"] == [0.2, 0.8]
    assert do["times"] == [0.0, 1.0]
    assert do["values"] == [100.0, 98.5]


def test_validate_csv_detects_missing_time():
    df = pd.DataFrame(
        {
            "A": [1, 2],
            "B": [3, 4],
        }
    )
    proc = CSVProcessor()
    errors = proc.validate_csv(df)
    assert any("No time column found" in e for e in errors)


def test_validate_csv_ok_with_time_and_data():
    df = pd.DataFrame(
        {
            "Time (h)": [0.0, 1.0],
            "OD 600": [0.1, 0.5],
        }
    )
    proc = CSVProcessor()
    errors = proc.validate_csv(df)
    assert errors == []


def test_identify_time_groups_kinds():
    df = pd.DataFrame(
        {
            "Time (h)": [0.0, 1.0],
            "A": [1.0, 2.0],
            "Timestamp": ["2025-01-01T08:00:00Z", "2025-01-01T09:00:00Z"],
            "B": [3.0, 4.0],
        }
    )
    proc = CSVProcessor()
    groups = proc._identify_time_groups(df)
    kinds = {g["kind"] for g in groups.values()}
    assert kinds == {"hours", "timestamp"}


def test_fallback_warning_logged_for_empty_code(caplog):
    processor = CSVProcessor(db=MagicMock(), require_db=True)
    processor.resolver = MagicMock()
    processor.resolver.resolve.return_value = ResolveResult(
        metric=None,
        confidence=0.0,
        candidates=[],
    )

    with caplog.at_level(logging.WARNING):
        code, status, _ = processor._resolve_variable("()")

    assert status == "fallback"
    assert "produced empty code" in caplog.text
    assert "using fallback" in caplog.text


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
        processor._resolve_variable("Temperature (C)")

    processor.db.begin_nested.assert_called_once()


def test_require_db_raises_runtime_error():
    processor = CSVProcessor(db=None, require_db=True)

    with pytest.raises(RuntimeError, match="Database session required"):
        processor._resolve_variable("Any Column")


NON_FINITE_CELLS = ["inf", "-inf", "Infinity", "-Infinity", "1e999", "1e309"]


def _write_csv(tmp_path, body: str) -> str:
    path = tmp_path / "series.csv"
    path.write_text(body, encoding="utf-8")
    return str(path)


def test_parse_to_raw_preserves_source_value_text(tmp_path):
    path = _write_csv(
        tmp_path,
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


def test_parse_to_raw_preserves_source_time_text(tmp_path):
    path = _write_csv(
        tmp_path,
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


def test_parse_to_raw_preserves_source_timestamp_text(tmp_path):
    path = _write_csv(
        tmp_path,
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
def test_parse_to_raw_rejects_non_finite_value(tmp_path, bad_value):
    path = _write_csv(tmp_path, f"Time (h),OD 600\n0.0,0.1\n1.0,{bad_value}\n")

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


@pytest.mark.parametrize("bad_time", NON_FINITE_CELLS)
def test_parse_to_raw_rejects_non_finite_time(tmp_path, bad_time):
    path = _write_csv(tmp_path, f"Time (h),OD 600\n0.0,0.1\n{bad_time},0.5\n")

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is False
    assert result["error_code"] == "non_finite_value"
    assert result["error_context"]["field"] == "time_hours"
    assert result["error_context"]["column"] == "Time (h)"
    assert result["error_context"]["row"] == 2


def test_process_file_rejects_non_finite_value(tmp_path):
    path = _write_csv(tmp_path, "Time (h),OD 600\n0.0,0.1\n1.0,inf\n")

    result = CSVProcessor(db=None, require_db=False).process_file(path)

    assert result["success"] is False
    assert result["error_code"] == "non_finite_value"
    assert result["measurements"] == []


def test_parse_to_raw_treats_nan_text_as_a_missing_cell(tmp_path):
    """pandas reads `nan` as NA before numeric parsing, so it is dropped, not a file failure."""
    path = _write_csv(tmp_path, "Time (h),OD 600\n0.0,0.1\n1.0,nan\n2.0,0.3\n")

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is True
    assert [record["value_numeric"] for record in result["raw_records"]] == [0.1, 0.3]


def test_parse_to_raw_still_skips_unparseable_text(tmp_path):
    path = _write_csv(tmp_path, "Time (h),OD 600\n0.0,0.1\n1.0,sensor fault\n2.0,0.3\n")

    result = CSVProcessor(db=None, require_db=False).parse_to_raw(path)

    assert result["success"] is True
    assert result["metadata"]["skipped_non_numeric"] == 1
    assert [record["value_numeric"] for record in result["raw_records"]] == [0.1, 0.3]


@pytest.mark.parametrize("method", ["parse_to_raw", "process_file"])
@pytest.mark.parametrize("origin_kind", [None, "derived", "declared"])
@pytest.mark.parametrize("mixed", [False, True])
def test_relative_projection_requires_a_declared_entirely_relative_source(
    tmp_path, method, origin_kind, mixed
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
    result = getattr(processor, method)(str(path))
    assert result["success"] is True
    rows = result["raw_records" if method == "parse_to_raw" else "measurements"]
    relative = next(row for row in rows if row["time_hours"] == 0.5)
    projected = origin_kind == "declared" and not mixed
    assert relative["ts_utc"] == (datetime(2025, 1, 1, 0, 30, tzinfo=UTC) if projected else None)
    assert relative.get("time_source", "export") == ("projected" if projected else "export")
    if method == "parse_to_raw":
        assert relative["coordinate_frame"] == "source_relative"
        assert result["metadata"]["origin_provenance"] == (None if mixed else "relative_frame")


@pytest.mark.parametrize("method", ["parse_to_raw", "process_file"])
def test_relative_projection_uses_elapsed_utc_across_dst(tmp_path, method):
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    path = tmp_path / "relative-dst.csv"
    path.write_text("Time (h),OD 600\n2,0.10\n")
    processor = CSVProcessor(
        db=None, require_db=False, origin_kind="declared",
        origin_ts_utc=datetime(2025, 11, 2, 0, 30, tzinfo=ZoneInfo("America/Los_Angeles")),
    )
    result = getattr(processor, method)(str(path))
    assert result["success"] is True
    rows = result["raw_records" if method == "parse_to_raw" else "measurements"]
    assert rows[0]["ts_utc"] == datetime(2025, 11, 2, 9, 30, tzinfo=UTC)
