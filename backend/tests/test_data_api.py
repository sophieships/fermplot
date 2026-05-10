"""Regression tests for bioprocess data endpoints."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.endpoints.data import (
    _average_duplicate_time_points,
    get_file_data,
    get_interpolated_data,
    get_normalized_data,
)
from app.schemas.bioprocess import BioprocessDataResponse, TimeSeriesData


def make_request(method: str = "GET", path: str = "/api/data/file-1/interpolated") -> Request:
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


def test_average_duplicate_time_points_sorts_and_averages():
    """Duplicate timestamps should be collapsed before interpolation."""
    times, values = _average_duplicate_time_points(
        [3.0, 1.0, 1.0, 0.0],
        [6.0, 4.0, 2.0, 0.0],
    )

    assert times == [0.0, 1.0, 3.0]
    assert values == [0.0, 3.0, 6.0]


@pytest.mark.asyncio
async def test_interpolated_data_averages_duplicate_timestamps():
    """Interpolation should use averaged values for duplicate timestamps."""
    raw_data = BioprocessDataResponse(
        file_id="file-1",
        filename="example.csv",
        unified_time=[0.0, 1.0, 2.0, 3.0],
        variables=[
            TimeSeriesData(
                variable_name="glucose",
                variable_display_name="Glucose",
                unit="g/L",
                times=[3.0, 1.0, 1.0, 0.0],
                values=[6.0, 4.0, 2.0, 0.0],
            )
        ],
        metadata={},
    )

    with patch(
        "app.api.endpoints.data._get_file_data_impl",
        new=MagicMock(return_value=raw_data),
    ):
        result = await get_interpolated_data(
            request=make_request(),
            file_id="file-1",
            max_points=10,
            quality=None,
            actor=MagicMock(),
            db=MagicMock(),
        )

    assert result["time_grid"] == [0.0, 1.0, 2.0, 3.0]
    assert result["data"]["Glucose"] == pytest.approx([0.0, 3.0, 4.5, 6.0])


@pytest.mark.asyncio
async def test_single_point_data_snaps_to_nearest_output_time():
    """Single-point series should use the derived output grid spacing."""
    raw_data = BioprocessDataResponse(
        file_id="file-1",
        filename="example.csv",
        unified_time=sorted([float(index) for index in range(21)] + [9.2]),
        variables=[
            TimeSeriesData(
                variable_name="ph",
                variable_display_name="pH",
                unit=None,
                times=[9.2],
                values=[7.5],
            )
        ],
        metadata={},
    )

    with patch(
        "app.api.endpoints.data._get_file_data_impl",
        new=MagicMock(return_value=raw_data),
    ):
        result = await get_interpolated_data(
            request=make_request(),
            file_id="file-1",
            max_points=10,
            quality=None,
            actor=MagicMock(),
            db=MagicMock(),
        )

    values = result["data"]["pH"]
    non_null_indexes = [index for index, value in enumerate(values) if value is not None]

    assert len(non_null_indexes) == 1

    nearest_index = min(
        range(len(result["time_grid"])),
        key=lambda index: abs(result["time_grid"][index] - 9.2),
    )
    assert non_null_indexes == [nearest_index]
    assert values[nearest_index] == 7.5


@pytest.mark.asyncio
async def test_get_file_data_filters_by_quality():
    """Curated data reads should honor comma-separated quality filters."""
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

    result = await get_file_data(
        request=make_request(path="/api/data/file-1?quality=good"),
        file_id="file-1",
        quality="good",
        actor=MagicMock(),
        db=db,
    )

    assert result.unified_time == [0.0]
    assert result.variables[0].values == [1.0]


@pytest.mark.asyncio
async def test_get_normalized_data_exposes_validation_flags_and_filters_quality():
    """Normalized diagnostics should return structured flags from the authoritative layer."""
    run = SimpleNamespace(id="run-1")
    normalized_rows = [
        (
            SimpleNamespace(
                id=uuid4(),
                data_source_id=uuid4(),
                raw_measurement_id=uuid4(),
                measurement_type_id=uuid4(),
                measurement_type_version=3,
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
    normalized_rows_query = (
        normalized_query.join.return_value.join.return_value.join.return_value.outerjoin.return_value
    )
    normalized_rows_query.filter.return_value.order_by.return_value.all.return_value = (
        normalized_rows
    )
    db = MagicMock()
    db.query.side_effect = [run_query, normalized_query]

    result = await get_normalized_data(
        request=make_request(path="/api/data/normalized?run_id=run-1&quality=suspect"),
        run_id="run-1",
        quality="suspect",
        actor=MagicMock(),
        db=db,
    )

    assert result.total == 1
    assert result.measurements[0].quality == "suspect"
    assert result.measurements[0].measurement_type_version == 3
    assert len(result.measurements[0].validation_flags) == 1
    flag = result.measurements[0].validation_flags[0]
    assert flag.rule == "above_range"
    assert flag.severity == "warn"
    assert flag.message == "Value exceeds the configured maximum"
    assert flag.params == {"value": 7.5, "max": 5.0}


@pytest.mark.asyncio
async def test_get_normalized_data_rejects_invalid_quality_filter():
    """Normalized diagnostics should reject legacy quality vocabulary."""
    db = MagicMock()

    with pytest.raises(HTTPException) as exc:
        await get_normalized_data(
            request=make_request(path="/api/data/normalized?run_id=run-1&quality=questionable"),
            run_id="run-1",
            quality="questionable",
            actor=MagicMock(),
            db=db,
        )

    assert exc.value.status_code == 422
