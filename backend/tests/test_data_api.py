"""Regression tests for bioprocess data endpoints."""

from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.endpoints.data import get_file_data, get_normalized_data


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


def test_get_file_data_filters_by_quality():
    file_record = SimpleNamespace(
        id="file-1",
        filename="example.csv",
        upload_metadata={},
    )
    rows = [
        (
            SimpleNamespace(
                quality="good",
                time_hours=0.0,
                value_numeric=1.0,
                measurement_metadata={
                    "variable_name": "legacy_glucose",
                    "variable_display_name": "Glucose",
                    "unit_symbol": "g/L",
                },
            ),
            SimpleNamespace(code="glucose", name="Glucose"),
        ),
        (
            SimpleNamespace(
                quality="bad",
                time_hours=1.0,
                value_numeric=9.0,
                measurement_metadata={
                    "variable_name": "legacy_glucose",
                    "variable_display_name": "Glucose",
                    "unit_symbol": "g/L",
                },
            ),
            SimpleNamespace(code="glucose", name="Glucose"),
        ),
    ]

    file_query = MagicMock()
    file_query.filter.return_value.first.return_value = file_record
    measurement_query = measurement_rows_query(rows)
    db = MagicMock()
    db.query.side_effect = [file_query, measurement_query]

    result = get_file_data(
        request=make_request(path="/api/data/file-1?quality=good"),
        file_id="file-1",
        quality="good",
        actor=MagicMock(),
        db=db,
    )

    assert result.unified_time == [0.0]
    assert result.variables[0].values == [1.0]


@pytest.mark.parametrize("unit_resolution,metadata", [
    ("resolved", None),
    ("absent", None),
    ("absent_default", {"unit_assumption": "metric_default"}),
    ("explicit_unresolved", {"source_unit_symbol": "mystery", "unit_normalized": False}),
    ("incompatible", {"code": "unit_incompatible", "unit_normalized": False}),
])
def test_get_normalized_data_exposes_validation_flags_and_filters_quality(
    unit_resolution, metadata
):
    run = SimpleNamespace(id="run-1")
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

    run_query = MagicMock()
    run_query.filter.return_value.first.return_value = run
    normalized_query = MagicMock()
    normalized_rows_query = normalized_query.join.return_value.join.return_value.join.return_value.outerjoin.return_value  # noqa: E501
    normalized_rows_query.filter.return_value.order_by.return_value.all.return_value = (
        normalized_rows
    )
    db = MagicMock()
    db.query.side_effect = [run_query, normalized_query]

    result = get_normalized_data(
        request=make_request(path="/api/data/normalized?run_id=run-1&quality=suspect"),
        run_id="run-1",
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
            run_id="run-1",
            quality="questionable",
            actor=MagicMock(),
            db=db,
        )

    assert exc.value.status_code == 422
