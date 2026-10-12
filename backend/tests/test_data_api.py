"""Regression tests for bioprocess data endpoints."""

from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from app.api.endpoints.data import get_file_data, get_normalized_data
from app.schemas.bioprocess import (
    BioprocessDataResponse,
    FileUploadResponse,
    NormalizedMeasurementPoint,
    TimeSeriesData,
)

NON_FINITE = [float("inf"), float("-inf"), float("nan")]


def make_request(method: str = "GET", path: str = "/api/data/file-1") -> Request:
    """Build a minimal Starlette request for rate-limited endpoint tests."""
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)


def measurement_rows_query(rows):
    """Build a query double for Measurement + MeasurementType reads."""
    query = MagicMock()
    query.outerjoin.return_value = query
    query.filter.return_value = query
    query.order_by.return_value = query
    query.all.return_value = rows
    return query


def curated_row(time_hours, value_numeric):
    """Build a curated glucose measurement row with its metric type."""
    return (
        SimpleNamespace(
            quality="good",
            time_hours=time_hours,
            value_numeric=value_numeric,
            measurement_metadata={},
        ),
        SimpleNamespace(code="glucose", name="Glucose"),
    )


def normalized_row(time_hours, value_numeric):
    """Build a good normalized glucose row with its source, raw row, type and unit."""
    return (
        SimpleNamespace(
            id=uuid4(),
            data_source_id=uuid4(),
            raw_measurement_id=uuid4(),
            measurement_type_id=uuid4(),
            measurement_type_version=1,
            unit_resolution="resolved",
            norm_metadata=None,
            time_hours=time_hours,
            ts_utc=None,
            value_numeric=value_numeric,
            value_text=None,
            quality="good",
            validation_flags=[],
        ),
        SimpleNamespace(run_id=uuid4()),
        SimpleNamespace(column_name="Glucose"),
        SimpleNamespace(code="glucose"),
        SimpleNamespace(symbol="g/L"),
    )


def normalized_db(rows):
    """Build a session double that finds run-1 and returns the given normalized rows."""
    run_query = MagicMock()
    run_query.filter.return_value.first.return_value = SimpleNamespace(id="run-1")
    normalized_query = MagicMock()
    normalized_rows_query = normalized_query.join.return_value.join.return_value.join.return_value.outerjoin.return_value  # noqa: E501
    normalized_rows_query.filter.return_value.order_by.return_value.all.return_value = rows
    db = MagicMock()
    db.query.side_effect = [run_query, normalized_query]
    return db


def test_get_file_data_filters_by_quality():
    file_record = SimpleNamespace(
        id="file-1",
        filename="example.csv",
        upload_metadata={},
    )
    rows = [
        (
            SimpleNamespace(
                quality=quality,
                time_hours=time,
                value_numeric=value,
                measurement_metadata={
                    "variable_name": "legacy_glucose",
                    "variable_display_name": "Glucose",
                    "unit_symbol": "g/L",
                },
            ),
            SimpleNamespace(code="glucose", name="Glucose"),
        )
        for quality, time, value in (("good", 0.0, 1.0), ("bad", 1.0, 9.0), ("good", 2.0, 3.0))
    ]

    file_query = MagicMock()
    file_query.filter.return_value.first.return_value = file_record
    measurement_query = measurement_rows_query(rows)
    db = MagicMock()
    db.query.side_effect = [file_query, measurement_query]

    result = get_file_data(
        request=make_request(path="/api/data/file-1?quality=good"),
        file_id="7a1c0d4e-2b3f-4c5d-8e6f-901a2b3c4d5e",
        quality="good",
        actor=MagicMock(),
        db=db,
    )

    assert result.unified_time == [0.0, 2.0]
    assert len(result.variables) == 1
    assert result.variables[0].times == [0.0, 2.0]
    assert result.variables[0].values == [1.0, 3.0]


@pytest.mark.parametrize(
    "unit_resolution,metadata",
    [
        ("resolved", None),
        ("absent", None),
        ("absent_default", {"unit_assumption": "metric_default"}),
        ("explicit_unresolved", {"source_unit_symbol": "mystery", "unit_normalized": False}),
        ("incompatible", {"code": "unit_incompatible", "unit_normalized": False}),
    ],
)
def test_get_normalized_data_exposes_validation_flags_and_filters_quality(
    unit_resolution, metadata
):
    normalized_rows = [
        (
            SimpleNamespace(
                id=uuid4(),
                data_source_id=uuid4(),
                raw_measurement_id=uuid4(),
                measurement_type_id=uuid4(),
                measurement_type_version=3,
                unit_resolution=unit_resolution,
                norm_metadata=metadata,
                time_hours=0.0,
                ts_utc=None,
                value_numeric=7.5,
                value_text=None,
                quality="suspect",
                validation_flags=[
                    {
                        "rule": "above_range",
                        "severity": "warn",
                        "message": "Value exceeds the configured maximum",
                        "params": {"value": 7.5, "max": 5.0},
                    }
                ],
            ),
            SimpleNamespace(run_id=uuid4()),
            SimpleNamespace(column_name="Glucose"),
            SimpleNamespace(code="glucose"),
            SimpleNamespace(symbol="g/L"),
        ),
        (
            SimpleNamespace(
                id=uuid4(),
                data_source_id=uuid4(),
                raw_measurement_id=uuid4(),
                measurement_type_id=uuid4(),
                measurement_type_version=3,
                unit_resolution=unit_resolution,
                norm_metadata=metadata,
                time_hours=1.0,
                ts_utc=None,
                value_numeric=3.0,
                value_text=None,
                quality="good",
                validation_flags=[],
            ),
            SimpleNamespace(run_id=uuid4()),
            SimpleNamespace(column_name="Glucose"),
            SimpleNamespace(code="glucose"),
            SimpleNamespace(symbol="g/L"),
        ),
    ]

    db = normalized_db(normalized_rows)

    result = get_normalized_data(
        request=make_request(path="/api/data/normalized?run_id=run-1&quality=suspect"),
        run_id="3f2e1d0c-9b8a-4765-a432-10fedcba9876",
        quality="suspect",
        actor=MagicMock(),
        db=db,
    )

    assert result.total == 1
    assert result.measurements[0].quality == "suspect"
    assert result.measurements[0].measurement_type_version == 3
    assert result.measurements[0].unit_resolution == unit_resolution
    assert result.measurements[0].normalization_metadata == metadata
    assert len(result.measurements[0].validation_flags) == 1
    flag = result.measurements[0].validation_flags[0]
    assert flag.rule == "above_range"
    assert flag.severity == "warn"
    assert flag.message == "Value exceeds the configured maximum"
    assert flag.params == {"value": 7.5, "max": 5.0}


def test_get_normalized_data_rejects_invalid_quality_filter():
    db = MagicMock()

    with pytest.raises(HTTPException) as exc:
        get_normalized_data(
            request=make_request(path="/api/data/normalized?run_id=run-1&quality=questionable"),
            run_id="3f2e1d0c-9b8a-4765-a432-10fedcba9876",
            quality="questionable",
            actor=MagicMock(),
            db=db,
        )

    assert exc.value.status_code == 422


def test_get_file_data_treats_stored_nan_as_no_reading():
    file_query = MagicMock()
    file_query.filter.return_value.first.return_value = SimpleNamespace(
        filename="example.csv", upload_metadata={}
    )
    rows = [
        curated_row(0.0, 1.0),
        curated_row(1.0, float("nan")),
        curated_row(float("nan"), 4.0),
        curated_row(2.0, 3.0),
    ]
    db = MagicMock()
    db.query.side_effect = [file_query, measurement_rows_query(rows)]

    result = get_file_data(
        request=make_request(),
        file_id="7a1c0d4e-2b3f-4c5d-8e6f-901a2b3c4d5e",
        quality=None,
        actor=MagicMock(),
        db=db,
    )

    assert result.unified_time == [0.0, 2.0]
    assert [(v.variable_name, v.times, v.values) for v in result.variables] == [
        ("glucose", [0.0, 2.0], [1.0, 3.0])
    ]


def test_get_normalized_data_returns_stored_nan_value_as_null():
    db = normalized_db(
        [
            normalized_row(0.0, float("nan")),
            normalized_row(float("nan"), 2.0),
            normalized_row(1.0, 3.0),
        ]
    )

    result = get_normalized_data(
        request=make_request(path="/api/data/normalized?run_id=run-1"),
        run_id="3f2e1d0c-9b8a-4765-a432-10fedcba9876",
        quality=None,
        actor=MagicMock(),
        db=db,
    )

    assert result.total == 2
    assert [(m.time_hours, m.value_numeric) for m in result.measurements] == [
        (0.0, None),
        (1.0, 3.0),
    ]


@pytest.mark.parametrize("bad", NON_FINITE)
def test_upload_response_rejects_non_finite_time_range(bad):
    with pytest.raises(ValidationError, match="finite"):
        FileUploadResponse(
            data_source_id="source-1",
            run_id="run-1",
            data_revision=1,
            filename="example.csv",
            status="completed",
            rows_processed=2,
            columns_detected=["Glucose"],
            time_ranges={"Glucose": [0.0, bad]},
            interpretation={
                "kind": "timeseries",
                "timestamp_policy": "relative_hours",
                "parser_version": "1",
                "fingerprint": "0" * 64,
            },
        )


@pytest.mark.parametrize("field", ["times", "values"])
@pytest.mark.parametrize("bad", NON_FINITE)
def test_time_series_rejects_non_finite_point(field, bad):
    points = {"times": [0.0, 1.0], "values": [0.5, 0.6]}
    points[field] = [0.0, bad]
    with pytest.raises(ValidationError, match="finite"):
        TimeSeriesData(
            variable_name="glucose", variable_display_name="Glucose", unit="g/L", **points
        )


@pytest.mark.parametrize("field", ["time_hours", "value_numeric"])
@pytest.mark.parametrize("bad", NON_FINITE)
def test_normalized_point_rejects_non_finite_number(field, bad):
    numbers = {"time_hours": 1.0, "value_numeric": 0.5, field: bad}
    with pytest.raises(ValidationError, match="finite"):
        NormalizedMeasurementPoint(
            id="normalized-1",
            run_id="run-1",
            data_source_id="source-1",
            raw_measurement_id="raw-1",
            measurement_type_id="type-1",
            variable_name="glucose",
            variable_display_name="Glucose",
            unit_resolution="resolved",
            **numbers,
        )


@pytest.mark.parametrize("bad", NON_FINITE)
def test_bioprocess_response_rejects_non_finite_unified_time(bad):
    with pytest.raises(ValidationError, match="finite"):
        BioprocessDataResponse(
            file_id="file-1",
            filename="example.csv",
            unified_time=[0.0, bad],
            variables=[],
            metadata={},
        )
