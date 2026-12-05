"""Golden-contract coverage for sample, assay and persisted analysis operations."""

from typing import Any
from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import AnalysisRun
from tests.contract_conformance._harness import (
    assert_nul_refused,
    authorized_headers,
    cases,
    check_case,
    operation_key,
    operations,
    registered,
    settings,
)
from tests.test_sample_commands import _sample
from tests.unit_resolution_support import keyed

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="samples") + operations(tag="analysis")
ASSAY_BODY = {
    "measurement_type_code": "synthetic_artifact_titer",
    "unit_symbol": "g/L-report",
    "value_numeric": 1,
}
MISSING_BODIES = {
    "POST /api/runs/{run_id}/samples": {"sample_code": "missing-parent", "sample_time_hours": 1},
    "POST /api/samples/{sample_id}/assay-results": ASSAY_BODY,
    "POST /api/samples/{sample_id}/corrections": {"volume_ml": 10, "reason": "Checked log"},
    "POST /api/assay-results/{result_id}/corrections": {
        "value_numeric": 2,
        "reason": "Checked log",
    },
}


@pytest.fixture
def lane_world(series_study, authed_client, ids, request):
    """Seed only the resources needed by the requested operation."""

    def build(operation):
        if "analysis" in operation.definition.raw["tags"]:
            study = request.getfixturevalue("artifact_study")
            with Session(study.engine) as db:
                execution = db.execute(
                    select(AnalysisRun.id, AnalysisRun.run_id)
                    .where(AnalysisRun.analysis_type == "scientific_scalar")
                    .order_by(AnalysisRun.created_at)
                    .limit(1)
                ).one()
            client = authed_client(study)
            headers = authorized_headers(study.actor)
            identifiers = ids(study, run_id=execution.run_id, analysis_run_id=execution.id)
        else:
            client = authed_client(series_study)
            headers = authorized_headers(series_study.actor)
            sample_id = _sample(client, headers, str(series_study.run_ids[0]))
            identifiers = ids(series_study, sample_id=sample_id)
            if any(parameter.name == "result_id" for parameter in operation.path_parameters):
                assay = client.post(
                    f"/api/samples/{sample_id}/assay-results",
                    headers=keyed(headers),
                    json=ASSAY_BODY,
                )
                assert assay.status_code == 201, assay.text
                identifiers = ids(
                    series_study, sample_id=sample_id, result_id=assay.json()["result"]["id"]
                )
        return client, headers, identifiers

    return build


def _not_found(case, response, identifiers):
    if response.status_code != 404 or response.json() != {"detail": {"code": "not_found"}}:
        return False
    return operation_key(case.operation) in {
        operation_key(op) for op in OPERATIONS if op.path_parameters
    } and any(value == identifiers[name][1] for name, value in (case.path_parameters or {}).items())


def _sample_time_source_length(case, response):
    return (
        operation_key(case.operation) == "POST /api/runs/{run_id}/samples"
        and isinstance(case.body, dict)
        and isinstance(case.body.get("time_source"), str)
        and len(case.body["time_source"]) > 20
        and response.status_code == 500
        and response.text == "Internal Server Error"
    )


KNOWN = (
    ("server-error", _sample_time_source_length),
    ("undeclared-status", _sample_time_source_length),
)


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_samples_analysis(operation, lane_world):
    """Exercise schema-valid, schema-invalid and missing-resource requests."""
    client, headers, identifiers = lane_world(operation)

    def not_found(case, response):
        return _not_found(case, response, identifiers)

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, known=KNOWN, not_found=not_found, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        if body := MISSING_BODIES.get(operation_key(operation)):
            case.body = body
            case.media_type = "application/json"
        check_case(case, client, known=KNOWN, not_found=not_found, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(
            case, client, invalid_body=True, known=KNOWN, not_found=not_found, prepare=prepare
        )

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


PIN_CASES: list[tuple[str, str, dict[str, Any], dict[str, Any] | None]] = [
    ("sample-list-dates", "GET /api/runs/{run_id}/samples", {}, None),
    ("sample-dates", "GET /api/samples/{sample_id}", {}, None),
    (
        "assay-cursor-error",
        "GET /api/runs/{run_id}/assay-results",
        {"after_id": str(uuid4())},
        None,
    ),
    ("sample-cursor-error", "GET /api/runs/{run_id}/samples", {"after_id": str(uuid4())}, None),
    ("assay-quality-error", "GET /api/runs/{run_id}/assay-results", {"quality": ""}, None),
    (
        "assay-metric-error",
        "POST /api/samples/{sample_id}/assay-results",
        {},
        {
            "measurement_type_code": "missing-conformance-metric",
            "unit_symbol": "g/L",
            "value_numeric": 1,
        },
    ),
    (
        "duplicate-sample",
        "POST /api/runs/{run_id}/samples",
        {},
        {"sample_code": "S-1", "sample_time_hours": 8},
    ),
    (
        "assay-offset-overflow",
        "GET /api/samples/{sample_id}/assay-results",
        {"offset": 9223372036854775808},
        None,
    ),
]
PIN_CASES += [
    (
        "sample-numeric-timestamp",
        "POST /api/runs/{run_id}/samples",
        {},
        {"sample_code": "numeric-timestamp", "sample_ts_utc": 81},
    ),
    (
        "sample-name-nul",
        "POST /api/runs/{run_id}/samples",
        {},
        {"sample_code": "nul-name", "sample_time_hours": 0, "sample_name": "\x00"},
    ),
    (
        "sample-metadata-key-nul",
        "POST /api/runs/{run_id}/samples",
        {},
        {"sample_code": "nul-metadata", "sample_time_hours": 0, "metadata": {"\x00": None}},
    ),
    (
        "sample-time-source-length",
        "POST /api/runs/{run_id}/samples",
        {},
        {"sample_code": "time-source-limit", "sample_time_hours": 0, "time_source": "a" * 21},
    ),
    (
        "sample-volume",
        "POST /api/runs/{run_id}/samples",
        {},
        {"sample_code": "volume", "sample_time_hours": 1, "volume_ml": 100},
    ),
    (
        "sample-volume-not-positive",
        "POST /api/runs/{run_id}/samples",
        {},
        {"sample_code": "volume-zero", "sample_time_hours": 1, "volume_ml": 0},
    ),
    (
        "sample-offset-overflow",
        "GET /api/runs/{run_id}/samples",
        {"offset": 9223372036854775808},
        None,
    ),
    ("analysis-offset-overflow", "GET /api/analysis-runs", {"offset": 9223372036854775808}, None),
]

PIN_CASES += [
    (
        "missing-" + op.definition.raw["operationId"],
        operation_key(op),
        {},
        MISSING_BODIES.get(operation_key(op)),
    )
    for op in OPERATIONS
    if op.path_parameters
]


NUL_LOCATIONS = {
    "sample-name-nul": ("body", "sample_name"),
    "sample-metadata-key-nul": ("body", "metadata", "\x00"),
}


@pytest.mark.parametrize(
    "pin,key,query,body", [pytest.param(*case, id=case[0]) for case in PIN_CASES]
)
def test_pin_samples_analysis(pin, key, query, body, lane_world):
    """Check one minimized request against the contract and its literal answer."""
    operation = next(op for op in OPERATIONS if operation_key(op) == key)
    client, headers, identifiers = lane_world(operation)
    path_parameters = {
        parameter.name: identifiers[parameter.name][int(pin.startswith("missing-"))]
        for parameter in operation.path_parameters
    }
    headers = {**headers, "Idempotency-Key": str(uuid4())}
    kwargs = {"path_parameters": path_parameters, "query": query, "headers": headers}
    if body is not None:
        kwargs["body"] = dict(body)
        kwargs["media_type"] = "application/json"
    case = operation.Case(**kwargs)
    invalid_body = pin in {"sample-numeric-timestamp", "sample-volume-not-positive"}
    response = check_case(case, client, invalid_body=invalid_body)
    if pin in NUL_LOCATIONS:
        assert_nul_refused(response, *NUL_LOCATIONS[pin])
    elif pin == "sample-numeric-timestamp":
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", "sample_ts_utc"]
    elif pin == "sample-volume-not-positive":
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", "volume_ml"]
    elif pin == "sample-volume":
        assert response.status_code == 201, response.text
        sample_id = response.json()["result"]["id"]
        read = client.get(f"/api/samples/{sample_id}", headers=headers)
        assert read.json()["volume_ml"] == 100.0
    elif pin.endswith("offset-overflow"):
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["query", "offset"]
    elif pin.startswith("missing-"):
        assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})
    elif pin == "duplicate-sample":
        assert (response.status_code, response.json()) == (
            409,
            {
                "detail": {
                    "code": "sample_code_exists",
                    "message": "Sample code 'S-1' already exists for this run",
                    "sample_code": "S-1",
                }
            },
        )
