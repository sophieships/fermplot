"""Malformed manual sample and assay inputs remain serializable at the HTTP boundary."""

import json
from uuid import uuid4

import pytest


@pytest.mark.parametrize(
    "field,max_length",
    [
        ("sample_code", 100),
        ("sample_name", 255),
        ("sample_ts_raw", 100),
        ("timezone", 64),
        ("time_source", 20),
        ("source_type", 50),
        ("phase_label", 100),
    ],
)
def test_overlong_sample_field_returns_422(field, max_length, api_client, principal_factory):
    principal = principal_factory("technician")
    client = api_client(principal=principal, authorization=principal, lifespan=False)
    response = client.post(
        f"/api/runs/{uuid4()}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 0, field: "a" * (max_length + 1)},
        headers={"Idempotency-Key": "overlong-sample"},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["body", field]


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
