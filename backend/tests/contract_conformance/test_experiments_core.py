"""Golden-contract requests for experiment discovery and core commands."""

from uuid import uuid4

import pytest
from hypothesis import given

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from tests.artifact_fixtures import build_study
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
PATHS = {
    "/api/experiments",
    "/api/experiments/facets",
    "/api/experiments/move-runs",
    "/api/experiments/owners",
    "/api/experiments/{experiment_id}",
    "/api/experiments/{experiment_id}/activity",
    "/api/experiments/{experiment_id}/duplicate",
    "/api/experiments/{experiment_id}/export",
    "/api/experiments/{experiment_id}/runs",
    "/api/experiments/{experiment_id}/runs/{run_id}/unassign",
    "/api/experiments/{experiment_id}/summary",
    "/api/experiments/{experiment_id}/transitions",
}
OPERATIONS = [op for op in operations(tag="experiments") if op.path in PATHS]


def _malformed_create(case, response):
    return (
        operation_key(case.operation) == "POST /api/experiments"
        and response.status_code == 400
        and response.json() == {"detail": "There was an error parsing the body"}
        and isinstance(case.body, bytes)
    )


OVERFLOW_PATHS = {
    "/api/experiments", "/api/experiments/facets", "/api/experiments/owners",
    "/api/experiments/{experiment_id}/activity",
}
NOT_FOUND_KEYS = {
    "GET /api/experiments/{experiment_id}", "POST /api/experiments",
    "PATCH /api/experiments/{experiment_id}",
    "GET /api/experiments/{experiment_id}/export",
}


def _overflow(case, response):
    return (
        case.method == "GET" and case.operation.path in OVERFLOW_PATHS
        and int((case.query or {}).get("offset", 0)) > 9223372036854775807
        and response.status_code == 500 and response.text == "Internal Server Error"
    )


def _not_found(case, response):
    return (
        operation_key(case.operation) in NOT_FOUND_KEYS and response.status_code == 404
        and response.json() == {"detail": {"code": "not_found"}}
    )


def _batch_validation(case, response):
    return (
        case.operation.path in {"/api/experiments/move-runs", "/api/experiments/{experiment_id}/runs",
                                   "/api/experiments/{experiment_id}/duplicate"}
        and response.status_code == 422
        and isinstance(response.json().get("detail"), dict)
        and response.json()["detail"].get("code") == "design_validation_failed"
    )


def _summary_validation(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/summary"
        and response.status_code == 422
        and response.json() == {"detail": {"code": "invalid_summary_selection"}}
    )


def _duplicate_created(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/duplicate"
        and response.status_code == 201
        and response.json().get("operation") == "experiment.duplicate"
        and response.json().get("status_code") == 201
    )


def _transition_conflict(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/transitions"
        and response.status_code == 409
        and response.json() == {"detail": {"code": "experiment_transition_conflict"}}
    )



def _duplicate_nul(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/duplicate"
        and isinstance(case.body, dict) and "\x00" in case.body.get("name", "")
        and response.status_code == 500 and response.text == "Internal Server Error"
    )


KNOWN = (
    ("undeclared-status", _malformed_create),
    ("server-error", _overflow), ("undeclared-status", _overflow),
    ("undeclared-status", _not_found), ("body-schema", _batch_validation),
    ("body-schema", _summary_validation), ("undeclared-status", _duplicate_created),
    ("undeclared-status", _transition_conflict),
    ("server-error", _duplicate_nul), ("undeclared-status", _duplicate_nul),
)


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_experiments_core(operation, series_study, authed_client, ids, principal_factory, tmp_path):
    """Exercise positive, schema-invalid body and missing-identifier requests."""
    actor = principal_factory(
        "admin", id=WORKSPACE_ADMIN_USER_ID, principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    client.headers.update(authorized_headers(actor))
    identifiers = ids(series_study)
    headers = authorized_headers(actor)

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if case.method in {"POST", "PATCH"} and "experiment_id" in (case.path_parameters or {}):
            if case.operation.path.endswith("/unassign"):
                target = build_study(
                    client, series_study.engine, actor, series_study.catalogue, tmp_path,
                )
                case.path_parameters.update(
                    experiment_id=str(target.experiment_id), run_id=str(target.run_ids[0]),
                )
            else:
                created = client.post(
                    "/api/experiments", headers={**headers, "Idempotency-Key": str(uuid4())},
                    json={"name": "Conformance target", "experiment_type": "optimization"},
                )
                assert created.status_code == 201, created.text
                case.path_parameters["experiment_id"] = created.json()["result"]["id"]
        if any(header.name.lower() == "if-match" for header in operation.headers):
            target = case.path_parameters["experiment_id"]
            case.headers["If-Match"] = client.get(
                f"/api/experiments/{target}", headers=headers,
            ).headers["ETag"]

    known = KNOWN

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        check_case(case, client, known=known)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=known)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


@pytest.mark.xfail(
    strict=True,
    reason="contract-conformance undeclared-status: malformed experiment JSON returns 400; issue TBD",
)
def test_pin_experiments_core_malformed_json(series_study, authed_client):
    """Pin the parser's undeclared status for malformed JSON bytes."""
    operation = next(op for op in OPERATIONS if operation_key(op) == "POST /api/experiments")
    case = operation.Case(
        body=b"\x80", media_type="application/json",
        headers={**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4())},
    )
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.parametrize("path", sorted(OVERFLOW_PATHS))
@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: offset exceeds PostgreSQL bigint; issue TBD")
def test_pin_experiments_core_offset(path, series_study, authed_client):
    """Pin schema-valid offsets outside the database integer range."""
    operation = next(op for op in OPERATIONS if op.path == path and op.method == "get")
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        query={"offset": 9223372036854775808}, headers=authorized_headers(series_study.actor),
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("key", sorted(NOT_FOUND_KEYS))
@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: invisible experiment reference returns 404; issue TBD")
def test_pin_experiments_core_not_found(key, series_study, authed_client):
    """Pin absent resources and invisible authored references."""
    operation = next(op for op in OPERATIONS if operation_key(op) == key)
    path = {"experiment_id": str(series_study.experiment_id)}
    body = None
    query = {}
    if key == "GET /api/experiments/{experiment_id}":
        path["experiment_id"] = str(uuid4())
    elif key == "GET /api/experiments/{experiment_id}/export":
        query = {"completion_snapshot_id": str(uuid4())}
    else:
        body = {"name": "Conformance", "experiment_type": "other", "owner_membership_id": str(uuid4())}
    client = authed_client(series_study)
    headers = {**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4())}
    if key.startswith("PATCH"):
        headers["If-Match"] = client.get(
            f"/api/experiments/{series_study.experiment_id}",
            headers=authorized_headers(series_study.actor),
        ).headers["ETag"]
    kwargs = {"body": body, "media_type": "application/json"} if body is not None else {}
    case = operation.Case(
        path_parameters=path, query=query,
        headers=headers, **kwargs,
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("suffix", ["move-runs", "{experiment_id}/runs", "{experiment_id}/duplicate"])
@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: batch validation detail is an object; issue TBD")
def test_pin_experiments_core_batch_validation(suffix, series_study, authed_client):
    """Pin destination validation responses against the declared error schema."""
    operation = next(op for op in OPERATIONS if op.path == f"/api/experiments/{suffix}")
    body = {"bindings": [{"run_id": str(series_study.run_ids[0])}]}
    if suffix == "move-runs":
        body = {"reason": "Move", "moves": [{"run_id": str(series_study.run_ids[0]),
                "expected_home_experiment_id": None, "experiment_id": str(series_study.experiment_id)}]}
    if suffix.endswith("duplicate"):
        body = {"name": " "}
    client = authed_client(series_study)
    headers = {**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4())}
    headers["If-Match"] = client.get(
        f"/api/experiments/{series_study.experiment_id}",
        headers=authorized_headers(series_study.actor),
    ).headers["ETag"]
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)}, body=body,
        media_type="application/json", headers=headers,
    )
    check_case(case, authed_client(series_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: summary validation detail is an object; issue TBD")
def test_pin_experiments_core_summary_selection(series_study, authed_client):
    """Pin a summary condition kind supplied without its factor."""
    operation = next(op for op in OPERATIONS if op.path.endswith("/summary"))
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        query={"condition_kind": "planned"}, headers=authorized_headers(series_study.actor),
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("suffix,body", [
    ("duplicate", {"name": "Conformance follow-up"}),
    ("transitions", {"action": "complete", "conclusion": "Conformance"}),
])
@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: core command result status is undocumented; issue TBD")
def test_pin_experiments_core_command_status(suffix, body, series_study, authed_client):
    """Pin successful duplication and lifecycle conflict statuses."""
    client = authed_client(series_study)
    client.headers.update(authorized_headers(series_study.actor))
    operation = next(op for op in OPERATIONS if op.path.endswith(f"/{suffix}"))
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)}, body=body,
        media_type="application/json", headers={**authorized_headers(series_study.actor),
            "Idempotency-Key": str(uuid4()), "If-Match": client.get(
                f"/api/experiments/{series_study.experiment_id}",
            ).headers["ETag"]},
    )
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: duplicate name contains NUL; issue TBD")
def test_pin_experiments_core_duplicate_nul(series_study, authed_client):
    """Pin a schema-valid name PostgreSQL cannot store."""
    client = authed_client(series_study)
    client.headers.update(authorized_headers(series_study.actor))
    operation = next(op for op in OPERATIONS if op.path.endswith("/duplicate"))
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        body={"name": "a\x00"}, media_type="application/json",
        headers={**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4()),
                 "If-Match": client.get(f"/api/experiments/{series_study.experiment_id}").headers["ETag"]},
    )
    check_case(case, client)
