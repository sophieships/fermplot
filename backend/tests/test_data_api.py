"""Regression tests for bioprocess data endpoints."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.requests import Request

from app.api.endpoints.data import (
    _average_duplicate_time_points,
    get_interpolated_data,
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
