"""Golden-contract coverage for response authoring, discovery and retained history."""

from functools import partial
from uuid import UUID, uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ResponseJob
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.response_fixtures import _spec
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operation_key,
    operations,
    registered,
    settings,
)

pytestmark = pytest.mark.integration
KEYS = {
    'GET /api/experiments/{experiment_id}/response-input-runs',
    'GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/acquisitions',
    'GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/events',
    'GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/phases',
    'GET /api/experiments/{experiment_id}/response-jobs',
    'GET /api/experiments/{experiment_id}/responses',
    'PUT /api/experiments/{experiment_id}/responses',
    'POST /api/experiments/{experiment_id}/responses/preview',
    'POST /api/experiments/{experiment_id}/responses/recompute',
    'POST /api/experiments/{experiment_id}/responses/refresh',
    'GET /api/experiments/{experiment_id}/responses/{response_id}/diff',
    'GET /api/experiments/{experiment_id}/responses/{response_id}/history',
    'GET /api/response-jobs/{job_id}',
    'POST /api/response-jobs/{job_id}/cancel',
}
OPERATIONS = [operation for operation in operations() if operation_key(operation) in KEYS]


DISCOVERY = [op for op in OPERATIONS if "/response-input-runs" in op.path]
NESTED_DISCOVERY = [op for op in DISCOVERY if "{run_id}" in op.path]
LISTS = [op for op in OPERATIONS if op.definition.raw["operationId"] in {
    "list_experiment_responses", "list_experiment_response_jobs",
    "list_response_input_acquisitions", "list_response_input_events",
    "list_response_input_phases", "get_experiment_response_history", "list_response_input_runs",
}]
VALIDATION_CODES = {
    **{operation_key(op): "invalid_response_input_selection" for op in DISCOVERY},
    "PUT /api/experiments/{experiment_id}/responses": "response_validation_failed",
    "POST /api/experiments/{experiment_id}/responses/preview": "preview_validation_failed",
    "POST /api/experiments/{experiment_id}/responses/recompute": "response_validation_failed",
    "POST /api/experiments/{experiment_id}/responses/refresh": "response_validation_failed",
}


@pytest.fixture
def response_world(artifact_study, authed_client):
    study = artifact_study
    client = authed_client(study)
    headers = authorized_headers(study.actor)
    with Session(study.engine) as db:
        job = db.scalar(select(ResponseJob).where(ResponseJob.experiment_id == study.experiment_id))
        study.job_id = job.id
        study.spec_version_id = job.spec_version_id
    history = client.get(
        f"/api/experiments/{study.experiment_id}/responses/{study.response_id}/history",
        params={"run_id": str(study.run_ids[0])}, headers=headers,
    )
    assert history.status_code == 200, history.text
    study.execution_id = history.json()["entries"][0]["analysis_run_id"]
    return study, client


def _prepare(case, client, *, study):
    case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
    if case.method in {"POST", "PUT"}:
        path = (
            f"/api/response-jobs/{case.path_parameters['job_id']}"
            if "job_id" in case.path_parameters
            else f"/api/experiments/{case.path_parameters['experiment_id']}"
        )
        current = client.get(path, headers=authorized_headers(study.actor))
        case.headers["If-Match"] = current.headers.get("ETag", '"missing"')
    if case.operation.path.endswith(("/history", "/diff")):
        case.query = {**(case.query or {}), "run_id": str(study.run_ids[0])}
        if case.operation.path.endswith("/diff"):
            case.query.update(
                from_execution_id=study.execution_id, to_execution_id=study.execution_id,
            )


def _not_found(case, response, *, study):
    if (operation_key(case.operation) not in KEYS or response.status_code != 404
            or response.json() != {"detail": {"code": "not_found"}}):
        return False
    existing = {
        str(study.experiment_id), str(study.response_id), str(study.job_id),
        str(study.spec_version_id), str(study.execution_id),
        *(str(value) for value in study.run_ids),
        *(str(value) for value in study.catalogue.values()),
    }

    def missing_uuid(value):
        if not isinstance(value, str):
            return False
        try:
            UUID(value)
        except ValueError:
            return False
        return value not in existing

    def missing_reference(value):
        if isinstance(value, list):
            return any(missing_reference(item) for item in value)
        if isinstance(value, dict):
            return any(
                missing_reference(item) if isinstance(item, (dict, list)) else
                missing_uuid(item) if key == "id" or key.endswith("_id") else False
                for key, item in value.items()
            )
        return missing_uuid(value)

    return (any(missing_uuid(value) for value in (case.path_parameters or {}).values())
            or any(missing_reference(value) for key, value in (case.query or {}).items()
                   if key == "ids" or key.endswith(("_id", "_ids")))
            or missing_reference(case.body))


def _home_as_reference(case, response, *, study):
    return (case.operation in NESTED_DISCOVERY
            and (case.path_parameters or {}).get("experiment_id") == str(study.experiment_id)
            and (case.path_parameters or {}).get("run_id") in {str(run) for run in study.run_ids}
            and (case.query or {}).get("as_reference") in (True, "true")
            and "ids" not in (case.query or {})
            and response.status_code == 404
            and response.json() == {"detail": {"code": "not_found"}})


def _custom_validation(case, response):
    return (response.status_code == 422
            and operation_key(case.operation) in VALIDATION_CODES
            and isinstance(response.json().get("detail"), dict)
            and response.json()["detail"].get("code") == VALIDATION_CODES[operation_key(case.operation)])


def _offset_overflow(case, response):
    return (case.operation in LISTS and response.status_code == 500
            and int((case.query or {}).get("offset", 0)) > 9223372036854775807
            and response.text == "Internal Server Error")


def _nul_search(case, response):
    return (case.operation.definition.raw["operationId"] in {
        "list_response_input_runs", "list_response_input_acquisitions",
    }
            and "\x00" in (case.query or {}).get("search", "")
            and response.status_code == 500 and response.text == "Internal Server Error")


def _nul_event_type(case, response):
    return (case.operation.definition.raw["operationId"] == "list_response_input_events"
            and "\x00" in (case.query or {}).get("event_type", "")
            and response.status_code == 500 and response.text == "Internal Server Error")


def _malformed_body(case, response):
    return (bool(case.operation.body) and isinstance(case.body, bytes)
            and response.status_code == 400
            and response.json() == {"detail": "There was an error parsing the body"})


KNOWN = (
    ("body-schema", _custom_validation),
    ("server-error", _offset_overflow),
    ("undeclared-status", _offset_overflow),
    ("server-error", _nul_search),
    ("undeclared-status", _nul_search),
    ("server-error", _nul_event_type),
    ("undeclared-status", _nul_event_type),
    ("undeclared-status", _malformed_body),
)


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_experiments_responses(operation, response_world, ids):
    study, client = response_world
    identifiers = ids(study)
    headers = authorized_headers(study.actor)
    prepare = partial(_prepare, study=study)
    known = (
        ("undeclared-status", partial(_not_found, study=study)),
        ("undeclared-status", partial(_home_as_reference, study=study)),
        *KNOWN,
    )

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=known)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


def _minimal_case(operation, study, *, missing=False):
    parameters = {
        "experiment_id": str(uuid4()) if missing else str(study.experiment_id),
        "run_id": str(study.run_ids[0]), "response_id": str(study.response_id),
        "job_id": str(uuid4()) if missing else str(study.job_id),
    }
    kwargs = {
        "path_parameters": {p.name: parameters[p.name] for p in operation.path_parameters},
        "headers": authorized_headers(study.actor),
    }
    if operation.body:
        if operation.method == "put":
            body = {"responses": [{"id": str(study.response_id), "label": "Mean"}]}
        elif operation.path.endswith("/preview"):
            body = {"run_id": str(study.run_ids[0]), "spec": _spec(study.catalogue)}
        else:
            body = {"run_ids": [str(study.run_ids[0])], "spec_version_ids": [str(uuid4())]}
        kwargs.update(body=body, media_type="application/json")
    return operation.Case(**kwargs)


@pytest.mark.parametrize("operation", [registered(op, marks=pytest.mark.xfail(
    strict=True, reason="#1706" if op in DISCOVERY
    else "#1707" if "/api/response-jobs/" in op.path else "#1573",
)) for op in OPERATIONS])
def test_pin_response_not_found(operation, response_world):
    study, client = response_world
    case = _minimal_case(operation, study, missing=True)
    check_case(case, client, prepare=partial(_prepare, study=study))


@pytest.mark.parametrize("operation", [registered(op, marks=pytest.mark.xfail(
    strict=True, reason="#1694" if op in DISCOVERY else {
        "list_experiment_response_jobs": "#1708",
        "list_experiment_responses": "#1709",
        "get_experiment_response_history": "#1710",
    }[op.definition.raw["operationId"]],
)) for op in LISTS])
def test_pin_response_offset_overflow(operation, response_world):
    study, client = response_world
    case = _minimal_case(operation, study)
    case.query = {"offset": 9223372036854775808}
    check_case(case, client, prepare=partial(_prepare, study=study))


@pytest.mark.xfail(strict=True, reason="#1670")
@pytest.mark.parametrize("operation", [registered(op) for op in DISCOVERY])
def test_pin_response_discovery_validation(operation, response_world):
    study, client = response_world
    case = _minimal_case(operation, study)
    case.query = {"ids": [str(study.run_ids[0])], "offset": 1}
    check_case(case, client)


@pytest.mark.parametrize("operation", [registered(op, marks=pytest.mark.xfail(
    strict=True, reason="#1571" if not op.path.endswith("/preview")
    else "#1606",
)) for op in OPERATIONS if operation_key(op) in VALIDATION_CODES and op not in DISCOVERY])
def test_pin_response_body_validation(operation, response_world):
    study, client = response_world
    case = _minimal_case(operation, study)
    case.body = {}
    check_case(case, client, invalid_body=True, prepare=partial(_prepare, study=study))


@pytest.mark.parametrize("operation", [registered(op, marks=pytest.mark.xfail(
    strict=True, reason="#1711" if op.definition.raw["operationId"] == "list_response_input_runs"
    else "contract-conformance server-error: NUL in acquisition search; issue TBD",
)) for op in OPERATIONS if op.definition.raw["operationId"] in {
    "list_response_input_runs", "list_response_input_acquisitions",
}])
def test_pin_response_nul_search(operation, response_world):
    study, client = response_world
    case = _minimal_case(operation, study)
    case.query = {"search": "\x00"}
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="#1561")
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS if op.body])
def test_pin_response_malformed_body(operation, response_world):
    study, client = response_world
    case = _minimal_case(operation, study)
    case.body = b"\xff"
    check_case(case, client, invalid_body=True, prepare=partial(_prepare, study=study))


@pytest.mark.xfail(strict=True, reason="#1706")
@pytest.mark.parametrize("operation", [registered(op) for op in NESTED_DISCOVERY])
def test_pin_response_home_as_reference(operation, response_world):
    study, client = response_world
    case = _minimal_case(operation, study)
    case.query = {"as_reference": True}
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: NUL in event type filter; issue TBD")
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS
                                       if op.definition.raw["operationId"] == "list_response_input_events"])
def test_pin_response_nul_event_type(operation, response_world):
    study, client = response_world
    case = _minimal_case(operation, study)
    case.query = {"event_type": "\x00"}
    check_case(case, client)
