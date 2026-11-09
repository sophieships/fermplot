"""Regression tests for bioprocess data endpoints."""

from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.endpoints.data import get_normalized_data
from app.schemas.bioprocess import (
    FileUploadResponse,
    NormalizedMeasurementPoint,
)
from tests.db_doubles import FakeQuery

NON_FINITE = [float("inf"), float("-inf"), float("nan")]


def normalized_row(time_hours, value_numeric):
    """Build a good normalized glucose row with its source, raw row, type, unit and curated row."""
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
        uuid4(),
        value_numeric,
        "good",
    )


def normalized_db(rows):
    """Build a session double that finds run-1 and returns the given normalized rows."""
    db = MagicMock()
    db.query.side_effect = [FakeQuery([SimpleNamespace(id="run-1")]), FakeQuery(rows)]
    return db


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
    unit_resolution, metadata, http_request, principal_factory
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
            uuid4(),
            7.5,
            "good",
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
            uuid4(),
            3.0,
            "good",
        ),
    ]

    db = normalized_db(normalized_rows)

    result = get_normalized_data(
        request=http_request(path="/api/data/normalized?run_id=run-1&quality=suspect"),
        run_id="3f2e1d0c-9b8a-4765-a432-10fedcba9876",
        quality="suspect",
        actor=principal_factory("viewer"),
        db=db,
    )

    assert result.total == 1
    assert result.measurements[0].quality == "suspect"
    assert result.measurements[0].curated_value_numeric == 7.5
    assert result.measurements[0].curated_quality == "good"
    assert result.measurements[0].measurement_type_version == 3
    assert result.measurements[0].unit_resolution == unit_resolution
    assert result.measurements[0].normalization_metadata == metadata
    assert len(result.measurements[0].validation_flags) == 1
    flag = result.measurements[0].validation_flags[0]
    assert flag.rule == "above_range"
    assert flag.severity == "warn"
    assert flag.message == "Value exceeds the configured maximum"
    assert flag.params == {"value": 7.5, "max": 5.0}


def test_get_normalized_data_rejects_invalid_quality_filter(http_request, principal_factory):
    db = MagicMock()

    with pytest.raises(HTTPException) as exc:
        get_normalized_data(
            request=http_request(path="/api/data/normalized?run_id=run-1&quality=questionable"),
            run_id="3f2e1d0c-9b8a-4765-a432-10fedcba9876",
            quality="questionable",
            actor=principal_factory("viewer"),
            db=db,
        )

    assert exc.value.status_code == 422


def test_get_normalized_data_returns_stored_nan_value_as_null(http_request, principal_factory):
    db = normalized_db(
        [
            normalized_row(0.0, float("nan")),
            normalized_row(1.0, 3.0),
        ]
    )

    result = get_normalized_data(
        request=http_request(path="/api/data/normalized?run_id=run-1"),
        run_id="3f2e1d0c-9b8a-4765-a432-10fedcba9876",
        quality=None,
        actor=principal_factory("viewer"),
        db=db,
    )

    assert result.total == 2
    assert [
        (m.time_hours, m.value_numeric, m.curated_value_numeric) for m in result.measurements
    ] == [
        (0.0, None, None),
        (1.0, 3.0, 3.0),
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
