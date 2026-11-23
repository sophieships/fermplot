"""Regression tests for bioprocess data endpoints."""

from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from app.api.endpoints.data import get_normalized_data
from app.kernel.refusals import Refusal
from app.schemas.bioprocess import FileUploadResponse, StoredPointRead

NON_FINITE = [float("inf"), float("-inf"), float("nan")]


def test_get_normalized_data_rejects_invalid_quality_filter(http_request, principal_factory):
    db = MagicMock()

    with pytest.raises(Refusal) as exc:
        get_normalized_data(
            request=http_request(path="/api/data/normalized?run_id=run-1&quality=questionable"),
            run_id="3f2e1d0c-9b8a-4765-a432-10fedcba9876",
            quality="questionable",
            actor=principal_factory("viewer"),
            db=db,
        )

    assert exc.value.status == 422
    assert exc.value.detail == {
        "code": "invalid_quality_filter",
        "message": "quality must be one of: good, suspect, bad (got 'questionable')",
    }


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
def test_stored_point_rejects_non_finite_number(field, bad):
    numbers = {"time_hours": 1.0, "value_numeric": 0.5, field: bad}
    with pytest.raises(ValidationError, match="finite"):
        StoredPointRead(
            run_id="run-1",
            data_source_id="source-1",
            column_name="Glucose",
            row_index=0,
            measurement_type_id="type-1",
            variable_name="glucose",
            unit_resolution="resolved",
            quality="good",
            curated_quality="good",
            **numbers,
        )
