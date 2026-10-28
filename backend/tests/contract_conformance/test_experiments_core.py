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
        operation_key(case.operation) in {"POST /api/experiments", "PATCH /api/experiments/{experiment_id}"}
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
    "GET /api/experiments/{experiment_id}/activity",
    "GET /api/experiments/{experiment_id}/summary",
    "POST /api/experiments/{experiment_id}/duplicate",
    "POST /api/experiments/{experiment_id}/runs",
    "POST /api/experiments/move-runs",
    "POST /api/experiments/{experiment_id}/transitions",
    "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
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
                                   "/api/experiments/{experiment_id}/duplicate",
                                   "/api/experiments/{experiment_id}/transitions"}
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



def _storage_nul(case, response):
    return (
        ((operation_key(case.operation) in {"POST /api/experiments", "POST /api/experiments/{experiment_id}/duplicate"}
          and isinstance(case.body, dict) and isinstance(case.body.get("name"), str)
          and "\x00" in case.body["name"])
         or (case.operation.path == "/api/experiments/{experiment_id}/runs/{run_id}/unassign"
             and isinstance(case.body, dict) and isinstance(case.body.get("reason"), str)
             and "\x00" in case.body["reason"])
         or (case.operation.path in {"/api/experiments/facets", "/api/experiments/owners"}
             and "\x00" in (case.query or {}).get("search", "")))
        and response.status_code == 500 and response.text == "Internal Server Error"
    )



def _export_validation(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/export"
        and response.status_code == 422
        and response.json() == {"detail": {"code": "invalid_export_selection"}}
    )


KNOWN = (
    ("undeclared-status", _malformed_create),
    ("server-error", _overflow), ("undeclared-status", _overflow),
    ("undeclared-status", _not_found), ("body-schema", _batch_validation),
    ("body-schema", _summary_validation), ("body-schema", _export_validation), ("undeclared-status", _duplicate_created),
    ("undeclared-status", _transition_conflict),
    ("server-error", _storage_nul), ("undeclared-status", _storage_nul),
)


class ContractDefect(AssertionError):
    """A dedicated pin reached its intended conformance oracle failure."""


def _pin(case, client, expected, **kwargs):
    try:
        check_case(case, client, **kwargs)
    except AssertionError as error:
        if f"{expected}:" not in str(error):
            raise
        raise ContractDefect(str(error)) from error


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
    strict=True, raises=ContractDefect,
    reason="contract-conformance undeclared-status: malformed experiment JSON returns 400; issue TBD",
)
@pytest.mark.parametrize("method", ["POST", "PATCH"])
def test_pin_experiments_core_malformed_json(method, series_study, authed_client):
    """Pin the parser's undeclared status for malformed JSON bytes."""
    operation = next(op for op in OPERATIONS if op.method.upper() == method
                     and op.path == ("/api/experiments" if method == "POST" else "/api/experiments/{experiment_id}"))
    case = operation.Case(
        body=b"\x80", media_type="application/json",
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        headers={**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4())},
    )
    _pin(case, authed_client(series_study), "undeclared-status", invalid_body=True)


@pytest.mark.parametrize("path", sorted(OVERFLOW_PATHS))
@pytest.mark.xfail(strict=True, raises=ContractDefect, reason="contract-conformance server-error: offset exceeds PostgreSQL bigint; issue TBD")
def test_pin_experiments_core_offset(path, series_study, authed_client):
    """Pin schema-valid offsets outside the database integer range."""
    operation = next(op for op in OPERATIONS if op.path == path and op.method == "get")
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        query={"offset": 9223372036854775808}, headers=authorized_headers(series_study.actor),
    )
    _pin(case, authed_client(series_study), "server-error")


@pytest.mark.parametrize("key", sorted(NOT_FOUND_KEYS))
@pytest.mark.xfail(strict=True, raises=ContractDefect, reason="contract-conformance undeclared-status: invisible experiment reference returns 404; issue TBD")
def test_pin_experiments_core_not_found(key, series_study, authed_client):
    """Pin absent resources and invisible authored references."""
    operation = next(op for op in OPERATIONS if operation_key(op) == key)
    path = {"experiment_id": str(series_study.experiment_id)}
    body = None
    query = {}
    if key in {"GET /api/experiments/{experiment_id}", "GET /api/experiments/{experiment_id}/activity"}:
        path["experiment_id"] = str(uuid4())
    elif key == "GET /api/experiments/{experiment_id}/export":
        query = {"completion_snapshot_id": str(uuid4())}
    elif key.endswith("/transitions"):
        path["experiment_id"] = str(uuid4())
        body = {"action": "start"}
    elif key.endswith("/unassign"):
        path.update(experiment_id=str(uuid4()), run_id=str(uuid4()))
        body = {"reason": "Conformance"}
    elif key.endswith("/summary"):
        query = {"reference_run_ids": [str(uuid4())]}
    elif key.endswith("/runs"):
        body = {"bindings": [{"run_id": str(uuid4()), "unit_id": str(uuid4())}]}
    elif key.endswith("move-runs"):
        body = {"reason": "Conformance", "moves": [{"run_id": str(uuid4()),
                "unit_id": str(uuid4()), "expected_home_experiment_id": None,
                "experiment_id": str(uuid4())}]}
    elif key.endswith("/duplicate"):
        body = {"name": "Conformance", "owner_membership_id": str(uuid4())}
    else:
        body = {"name": "Conformance", "experiment_type": "other", "owner_membership_id": str(uuid4())}
    client = authed_client(series_study)
    headers = {**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4())}
    if key.startswith("PATCH") or key.endswith(("/duplicate", "/runs")):
        headers["If-Match"] = client.get(
            f"/api/experiments/{series_study.experiment_id}",
            headers=authorized_headers(series_study.actor),
        ).headers["ETag"]
    kwargs = {"body": body, "media_type": "application/json"} if body is not None else {}
    case = operation.Case(
        path_parameters=path, query=query,
        headers=headers, **kwargs,
    )
    _pin(case, authed_client(series_study), "undeclared-status")


@pytest.mark.parametrize("suffix", ["move-runs", "{experiment_id}/runs", "{experiment_id}/duplicate", "{experiment_id}/transitions"])
@pytest.mark.xfail(strict=True, raises=ContractDefect, reason="contract-conformance body-schema: batch validation detail is an object; issue TBD")
def test_pin_experiments_core_batch_validation(suffix, series_study, authed_client):
    """Pin destination validation responses against the declared error schema."""
    operation = next(op for op in OPERATIONS if op.path == f"/api/experiments/{suffix}")
    body = {"bindings": [{"run_id": str(series_study.run_ids[0])}]}
    if suffix == "move-runs":
        body = {"reason": "Move", "moves": [{"run_id": str(series_study.run_ids[0]),
                "expected_home_experiment_id": None, "experiment_id": str(series_study.experiment_id)}]}
    if suffix.endswith("duplicate"):
        body = {"name": " "}
    if suffix.endswith("transitions"):
        body = {"action": "complete", "conclusion": " "}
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
    _pin(case, authed_client(series_study), "body-schema")


@pytest.mark.xfail(strict=True, raises=ContractDefect, reason="contract-conformance body-schema: summary validation detail is an object; issue TBD")
def test_pin_experiments_core_summary_selection(series_study, authed_client):
    """Pin a summary condition kind supplied without its factor."""
    operation = next(op for op in OPERATIONS if op.path.endswith("/summary"))
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        query={"condition_kind": "planned"}, headers=authorized_headers(series_study.actor),
    )
    _pin(case, authed_client(series_study), "body-schema")


@pytest.mark.parametrize("suffix,body", [
    ("duplicate", {"name": "Conformance follow-up"}),
    ("transitions", {"action": "complete", "conclusion": "Conformance"}),
])
@pytest.mark.xfail(strict=True, raises=ContractDefect, reason="contract-conformance undeclared-status: core command result status is undocumented; issue TBD")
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
    _pin(case, client, "undeclared-status")


@pytest.mark.xfail(strict=True, raises=ContractDefect, reason="contract-conformance server-error: duplicate name contains NUL; issue TBD")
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
    _pin(case, client, "server-error")


@pytest.mark.parametrize("target", ["create", "facets", "owners", "unassign"])
@pytest.mark.xfail(strict=True, raises=ContractDefect, reason="contract-conformance server-error: PostgreSQL input contains NUL; issue TBD")
def test_pin_experiments_core_storage_nul(target, series_study, authed_client, tmp_path):
    """Pin NUL text in authored names, discovery searches and unassignment reasons."""
    client = authed_client(series_study)
    client.headers.update(authorized_headers(series_study.actor))
    path = "/api/experiments"
    kwargs = {"body": {"name": "\x00", "experiment_type": "other"}, "media_type": "application/json"}
    method = "post"
    identifiers = {}
    headers = {**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4())}
    if target in {"facets", "owners"}:
        path += f"/{target}"
        method = "get"
        kwargs = {"query": {"search": "\x00"}}
    if target == "unassign":
        study = build_study(client, series_study.engine, series_study.actor, series_study.catalogue, tmp_path)
        path += "/{experiment_id}/runs/{run_id}/unassign"
        identifiers = {"experiment_id": str(study.experiment_id), "run_id": str(study.run_ids[0])}
        headers["If-Match"] = client.get(f"/api/experiments/{study.experiment_id}").headers["ETag"]
        kwargs = {"body": {"reason": "\x00"}, "media_type": "application/json"}
    operation = next(op for op in OPERATIONS if op.path == path and op.method == method)
    case = operation.Case(path_parameters=identifiers, headers=headers, **kwargs)
    _pin(case, client, "server-error")


@pytest.mark.xfail(strict=True, raises=ContractDefect, reason="contract-conformance body-schema: export validation detail is an object; issue TBD")
def test_pin_experiments_core_export_selection(series_study, authed_client):
    """Pin the export query's invalid selection response."""
    operation = next(op for op in OPERATIONS if op.path.endswith("/export"))
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        query={"factor_version_ids": ""}, headers=authorized_headers(series_study.actor),
    )
    _pin(case, authed_client(series_study), "body-schema")


@pytest.mark.parametrize("path", [
    "/api/experiments/move-runs",
    "/api/experiments/{experiment_id}/duplicate",
    "/api/experiments/{experiment_id}/runs",
    "/api/experiments/{experiment_id}/runs/{run_id}/unassign",
    "/api/experiments/{experiment_id}/transitions",
])
@pytest.mark.xfail(strict=True, raises=ContractDefect, reason="contract-conformance undeclared-status: malformed command JSON returns400; issue TBD")
def test_pin_experiments_core_malformed_commands(path, series_study, authed_client):
    """Confirm each command router's malformed JSON parser response."""
    operation = next(op for op in OPERATIONS if op.path == path)
    case = operation.Case(
        body=b"\x80", media_type="application/json",
        path_parameters={"experiment_id": str(series_study.experiment_id), "run_id": str(series_study.run_ids[0])},
        headers={**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4())},
    )
    _pin(case, authed_client(series_study), "undeclared-status", invalid_body=True)
