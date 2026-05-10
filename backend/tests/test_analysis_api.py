"""Tests for analysis endpoint quality filtering."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.endpoints.analysis import analyze_data


def make_request() -> Request:
    """Build a minimal request object for analysis endpoint tests."""
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/analyze/file-1",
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


@pytest.mark.asyncio
async def test_analyze_data_filters_measurements_by_quality():
    """Analysis should ignore rows outside the requested quality set."""
    file_query = MagicMock()
    file_query.filter.return_value.first.return_value = SimpleNamespace(
        id="file-1",
        filename="example.csv",
    )

    measurement_query = measurement_rows_query([
        (
            SimpleNamespace(
                quality="good",
                time_hours=0.0,
                value_numeric=0.2,
                measurement_metadata={
                    "variable_name": "legacy_biomass",
                    "variable_display_name": "Biomass",
                    "unit_symbol": "OD",
                },
            ),
            SimpleNamespace(code="biomass", name="Biomass"),
        ),
        (
            SimpleNamespace(
                quality="bad",
                time_hours=1.0,
                value_numeric=0.8,
                measurement_metadata={
                    "variable_name": "legacy_biomass",
                    "variable_display_name": "Biomass",
                    "unit_symbol": "OD",
                },
            ),
            SimpleNamespace(code="biomass", name="Biomass"),
        ),
        (
            SimpleNamespace(
                quality="good",
                time_hours=2.0,
                value_numeric=1.6,
                measurement_metadata={
                    "variable_name": "legacy_biomass",
                    "variable_display_name": "Biomass",
                    "unit_symbol": "OD",
                },
            ),
            SimpleNamespace(code="biomass", name="Biomass"),
        ),
    ])

    db = MagicMock()
    db.query.side_effect = [file_query, measurement_query]

    with (
        patch(
            "app.api.endpoints.analysis._get_variable_codes_by_role",
            side_effect=[["biomass"], [], [], []],
        ),
        patch(
            "app.api.endpoints.analysis.BioprocessCalculator.calculate_growth_rate",
            return_value={
                "growth_rate": 0.4,
                "r_squared": 0.99,
                "exponential_phase": (0.0, 2.0),
                "doubling_time": 1.73,
            },
        ) as mock_growth,
    ):
        result = await analyze_data(
            request=make_request(),
            file_id="file-1",
            quality="good",
            actor=MagicMock(),
            db=db,
        )

    mock_growth.assert_called_once_with([0.0, 2.0], [0.2, 1.6])
    assert result["analyses"]["growth_rate"]["variable_used"] == "Biomass"


@pytest.mark.asyncio
async def test_analyze_data_rejects_legacy_quality_filter():
    """Analysis should reject unsupported quality values."""
    db = MagicMock()

    with pytest.raises(HTTPException) as exc:
        await analyze_data(
            request=make_request(),
            file_id="file-1",
            quality="questionable",
            actor=MagicMock(),
            db=db,
        )

    assert exc.value.status_code == 422
