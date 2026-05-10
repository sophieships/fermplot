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

    db = MagicMock()
    db.query.side_effect = [file_query]

    with patch(
        "app.api.endpoints.analysis.analysis_service.run_file_analysis",
        return_value=SimpleNamespace(
            legacy_response={
                "file_id": "file-1",
                "filename": "example.csv",
                "analysis_run_id": "analysis-1",
                "analyses": {
                    "growth_rate": {
                        "growth_rate": 0.4,
                        "variable_used": "Biomass",
                    }
                },
            }
        ),
    ) as mock_run:
        result = await analyze_data(
            request=make_request(),
            file_id="file-1",
            quality="good",
            actor=SimpleNamespace(display_name="tester"),
            db=db,
        )

    assert mock_run.call_args.kwargs["quality_filter"] == ("good",)
    assert result["analyses"]["growth_rate"]["variable_used"] == "Biomass"
    assert result["analysis_run_id"] == "analysis-1"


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
