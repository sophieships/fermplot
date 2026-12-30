"""Golden-contract coverage for sample, assay and persisted analysis operations."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import AnalysisRun
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    missing_refusals,
    operation_key,
    operations,
    refusal,
    registered,
    send,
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
def study_snapshot_name(request):
    if "operation" not in request.fixturenames:
        return "artifact" if "artifact_study" in request.fixturenames else "series"
    operation = request.getfixturevalue("operation")
    return "artifact" if "analysis" in operation.definition.raw["tags"] else "series"


@pytest.fixture
def lane_world(operation, study_snapshot_name, authed_client, ids, request):
    """Seed only the resources needed by the requested operation."""

    study = request.getfixturevalue(f"{study_snapshot_name}_study")
    client = authed_client(study)
    headers = authorized_headers(study.actor)
    if study_snapshot_name == "artifact":
        with Session(study.engine) as db:
            execution = db.execute(
                select(AnalysisRun.id, AnalysisRun.run_id)
                .where(AnalysisRun.analysis_type == "scientific_scalar")
                .order_by(AnalysisRun.created_at)
                .limit(1)
            ).one()
        identifiers = ids(study, run_id=execution.run_id, analysis_run_id=execution.id)
    else:
        sample_id = _sample(client, headers, str(study.run_ids[0]))
        identifiers = ids(study, sample_id=sample_id)
        if any(parameter.name == "result_id" for parameter in operation.path_parameters):
            assay = client.post(
                f"/api/samples/{sample_id}/assay-results",
                headers=keyed(headers),
                json=ASSAY_BODY,
            )
            assert assay.status_code == 201, assay.text
            identifiers = ids(study, sample_id=sample_id, result_id=assay.json()["result"]["id"])
    return client, headers, identifiers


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
    client, headers, identifiers = lane_world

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


def test_sample_requests_conform(series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    run = {"run_id": series_study.run_ids[0]}
    sample = {"sample_id": _sample(client, headers, str(series_study.run_ids[0]))}
    results = "/api/samples/{sample_id}/assay-results"
    addressed = [op for op in operations(tag="samples") if op.path_parameters]
    answers = missing_refusals(client, headers, addressed, {}, MISSING_BODIES)
    assert answers == dict.fromkeys(answers, (404, "not_found"))

    assert send(client, headers, "GET /api/runs/{run_id}/samples", path=run).status_code == 200
    assert send(client, headers, "GET /api/samples/{sample_id}", path=sample).status_code == 200
    cursor = {"after_id": str(uuid4())}
    for key, query in (
        ("GET /api/runs/{run_id}/assay-results", cursor),
        ("GET /api/runs/{run_id}/samples", cursor),
        ("GET /api/runs/{run_id}/assay-results", {"quality": ""}),
    ):
        response = send(client, headers, key, path=run, query=query)
        assert response.status_code == 422, (key, query, response.text)
    unknown = {**ASSAY_BODY, "measurement_type_code": "missing-conformance-metric"}
    unnamed = send(client, headers, f"POST {results}", path=sample, body=unknown)
    assert refusal(unnamed) == (422, "unknown_metric")

    create = "POST /api/runs/{run_id}/samples"
    timed = {"sample_code": "volume", "sample_time_hours": 1}
    duplicate = send(client, headers, create, path=run, body={**timed, "sample_code": "S-1"})
    assert refusal(duplicate) == (409, "sample_code_exists")
    for change in ({"volume_ml": 0}, {"time_source": "a" * 21}):
        response = send(client, headers, create, path=run, body={**timed, **change})
        assert response.status_code == 422, (change, response.text)
    created = send(client, headers, create, path=run, body={**timed, "volume_ml": 100})
    assert created.status_code == 201, created.text


def test_analysis_requests_for_a_missing_row_answer_not_found(artifact_study, authed_client):
    addressed = [op for op in operations(tag="analysis") if op.path_parameters]
    headers = authorized_headers(artifact_study.actor)
    answers = missing_refusals(authed_client(artifact_study), headers, addressed, {}, {})
    assert answers == dict.fromkeys(answers, (404, "not_found"))
