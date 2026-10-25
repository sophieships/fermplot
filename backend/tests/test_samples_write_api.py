"""Malformed manual sample and assay inputs remain serializable at the HTTP boundary."""

import json
from uuid import uuid4

import pytest


@pytest.mark.parametrize(
    "kind,body",
    [
        ("samples", {"sample_code": "S-1"}),
        ("samples", {"sample_code": "S-1", "sample_time_hours": float("inf")}),
        ("assay-results", {"measurement_type_code": "glucose", "unit_symbol": "g/L"}),
        ("assay-results", {"measurement_type_code": "glucose", "value_numeric": 1}),
        (
            "assay-results",
            {
                "measurement_type_code": "glucose",
                "unit_symbol": "g/L",
                "value_numeric": 1,
                "value_text": "also",
            },
        ),
        (
            "assay-results",
            {
                "measurement_type_code": "glucose",
                "unit_symbol": "g/L",
                "unit_id": str(uuid4()),
                "value_numeric": 1,
            },
        ),
        *[
            (
                "assay-results",
                {"measurement_type_code": "glucose", "unit_symbol": "g/L", "value_numeric": value},
            )
            for value in (float("inf"), float("-inf"), float("nan"))
        ],
        (
            "assay-results",
            {
                "measurement_type_code": "glucose",
                "unit_symbol": "g/L",
                "value_numeric": 1,
                "dilution_factor": float("inf"),
            },
        ),
    ],
)
def test_invalid_manual_input_returns_serializable_422(kind, body, api_client, principal_factory):
    principal = principal_factory("technician")
    client = api_client(principal=principal, authorization=principal, lifespan=False)
    parent = "runs" if kind == "samples" else "samples"
    response = client.post(
        f"/api/{parent}/{uuid4()}/{kind}",
        content=json.dumps(body).replace("Infinity", "1e999"),
        headers={"content-type": "application/json", "Idempotency-Key": "invalid-input"},
    )
    assert response.status_code == 422, response.text
    if kind == "samples" and "sample_time_hours" in body:
        assert response.json()["detail"][0]["input"] == "inf"
