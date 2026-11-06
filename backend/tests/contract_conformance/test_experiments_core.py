"""Golden-contract requests for experiment discovery and core commands."""

from uuid import uuid4
from functools import partial

import pytest
from hypothesis import given, strategies as st

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID, membership_id
from tests.artifact_fixtures import build_study
from tests.contract_conformance._experiments_core_cases import (
    KNOWN, _not_found, FINAL_BRANCH_REQUESTS,
    MALFORMED_JSON_PINS, OFFSET_PINS, NOT_FOUND_PINS, BATCH_VALIDATION_PINS, COMMAND_STATUS_PINS, STORAGE_NUL_PINS, MALFORMED_COMMANDS_PINS,
)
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


@pytest.mark.conformance_sweep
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

    known = (*KNOWN, ("undeclared-status", partial(
        _not_found, identifiers=identifiers, engine=series_study.engine,
    )))

    @settings
    @given(case=cases(operation, identifiers, headers=headers), real_references=st.booleans())
    def valid(case, real_references):
        if real_references and isinstance(case.body, dict):
            if case.body.get("owner_membership_id") is not None:
                case.body["owner_membership_id"] = str(membership_id(actor.id, DEVELOPMENT_SANDBOX_ID))
            if case.body.get("predecessor_id") is not None:
                case.body["predecessor_id"] = str(series_study.experiment_id)
        if real_references and isinstance((case.query or {}).get("run_ids"), list):
            case.query["run_ids"] = [str(series_study.run_ids[0])]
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


@pytest.mark.parametrize('method', MALFORMED_JSON_PINS)
def test_pin_experiments_core_malformed_json(method, series_study, authed_client):
    """Pin the parser's undeclared status for malformed JSON bytes."""
    operation = next(op for op in OPERATIONS if op.method.upper() == method
                     and op.path == ("/api/experiments" if method == "POST" else "/api/experiments/{experiment_id}"))
    case = operation.Case(
        body=b"\x80", media_type="application/json",
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        headers={**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4())},
    )
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.parametrize('path', OFFSET_PINS)
def test_pin_experiments_core_offset(path, series_study, authed_client):
    operation = next(op for op in OPERATIONS if op.path == path and op.method == "get")
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        query={"offset": 9223372036854775808}, headers=authorized_headers(series_study.actor),
    )
    response = check_case(case, authed_client(series_study))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "offset"]


@pytest.mark.parametrize('key', NOT_FOUND_PINS)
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
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize('suffix', BATCH_VALIDATION_PINS)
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
    check_case(case, authed_client(series_study))


@pytest.mark.xfail(strict=True, reason='#1590')
def test_pin_experiments_core_summary_selection(series_study, authed_client):
    """Pin a summary condition kind supplied without its factor."""
    operation = next(op for op in OPERATIONS if op.path.endswith("/summary"))
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        query={"condition_kind": "planned"}, headers=authorized_headers(series_study.actor),
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize('suffix,body', COMMAND_STATUS_PINS)
def test_pin_experiments_core_command_status(suffix, body, series_study, authed_client):
    """Pin successful duplication and lifecycle conflict statuses."""
    client = authed_client(series_study)
    client.headers.update(authorized_headers(series_study.actor))
    operation = next(op for op in OPERATIONS if op.path.endswith(f"/{suffix}"))
    target = str(series_study.experiment_id)
    if suffix == "transitions":
        created = client.post(
            "/api/experiments", headers={"Idempotency-Key": str(uuid4())},
            json={"name": "Conformance planned target", "experiment_type": "other"},
        )
        assert created.status_code == 201, created.text
        target = created.json()["result"]["id"]
    case = operation.Case(
        path_parameters={"experiment_id": target}, body=body,
        media_type="application/json", headers={**authorized_headers(series_study.actor),
            "Idempotency-Key": str(uuid4()), "If-Match": client.get(
                f"/api/experiments/{target}",
            ).headers["ETag"]},
    )
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason='#1580')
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


@pytest.mark.parametrize('target', STORAGE_NUL_PINS)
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
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason='#1584')
def test_pin_experiments_core_export_selection(series_study, authed_client):
    """Pin the export query's invalid selection response."""
    operation = next(op for op in OPERATIONS if op.path.endswith("/export"))
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        query={"factor_version_ids": ""}, headers=authorized_headers(series_study.actor),
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize('path', MALFORMED_COMMANDS_PINS)
def test_pin_experiments_core_malformed_commands(path, series_study, authed_client):
    """Confirm each command router's malformed JSON parser response."""
    operation = next(op for op in OPERATIONS if op.path == path)
    case = operation.Case(
        body=b"\x80", media_type="application/json",
        path_parameters={"experiment_id": str(series_study.experiment_id), "run_id": str(series_study.run_ids[0])},
        headers={**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4())},
    )
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.xfail(strict=True, reason='#1591')
def test_pin_experiments_core_completion_acknowledgment(series_study, authed_client):
    """Pin completion without acknowledgment when the active study has no responses."""
    client = authed_client(series_study)
    client.headers.update(authorized_headers(series_study.actor))
    operation = next(op for op in OPERATIONS if op.path.endswith("/transitions"))
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        body={"action": "complete", "conclusion": "Conformance"}, media_type="application/json",
        headers={**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4()),
                 "If-Match": client.get(f"/api/experiments/{series_study.experiment_id}").headers["ETag"]},
    )
    check_case(case, client)


@pytest.mark.parametrize("candidate", [
    pytest.param("unassign-list-body", marks=pytest.mark.xfail(strict=True, reason="body-schema; #1571")),
    pytest.param("unassign-missing-reason-extra-key", marks=pytest.mark.xfail(strict=True, reason="body-schema; #1571")),
    pytest.param("patch-program-nul", marks=pytest.mark.xfail(strict=True, reason="server-error; #1684")),
    pytest.param("unassign-null-body", marks=pytest.mark.xfail(strict=True, reason="body-schema; #1571")),
    pytest.param("create-program-nul", marks=pytest.mark.xfail(strict=True, reason="server-error; #1579")),
    pytest.param("patch-objective-nul", marks=pytest.mark.xfail(strict=True, reason="server-error; #1684")),
    pytest.param("unassign-reason-missing", marks=pytest.mark.xfail(strict=True, reason="body-schema; #1571")),
    pytest.param("summary-recorded-factor-missing", marks=pytest.mark.xfail(strict=True, reason="undeclared-status; #1573")),
    pytest.param("search-nul", marks=pytest.mark.xfail(strict=True, reason="#1683")),
    pytest.param("predecessor-missing", marks=pytest.mark.xfail(strict=True, reason="#1573")),
    pytest.param("description-nul", marks=pytest.mark.xfail(strict=True, reason="#1684")),
    pytest.param("duplicate-unit-missing", marks=pytest.mark.xfail(strict=True, reason="#1573")),
    pytest.param("export-unit-missing", marks=pytest.mark.xfail(strict=True, reason="#1592")),
    pytest.param("unassign-whitespace", marks=pytest.mark.xfail(strict=True, reason="#1571")),
    pytest.param("summary-response-missing", marks=pytest.mark.xfail(strict=True, reason="#1573")),
    pytest.param("create-description-nul", marks=pytest.mark.xfail(strict=True, reason="server-error: NUL description; #1579")),
    pytest.param("patch-name-nul", marks=pytest.mark.xfail(strict=True, reason="server-error: NUL name; #1684")),
    pytest.param("duplicate-override-missing", marks=pytest.mark.xfail(strict=True, reason="undeclared-status: missing override unit; #1573")),
    pytest.param("unassign-invalid-json", marks=pytest.mark.xfail(strict=True, reason="body-schema: malformed unassign JSON; #1571")),
    pytest.param("create-objective-nul", marks=pytest.mark.xfail(strict=True, reason="server-error: NUL objective; #1579")),
    pytest.param("patch-predecessor-missing", marks=pytest.mark.xfail(strict=True, reason="undeclared-status: missing predecessor; #1573")),
    pytest.param("unassign-reason-long", marks=pytest.mark.xfail(strict=True, reason="body-schema: overlong unassignment reason; #1571")),
    pytest.param("summary-run-missing", marks=pytest.mark.xfail(strict=True, reason="undeclared-status: missing summary run; #1573")),
    pytest.param("summary-factor-missing", marks=pytest.mark.xfail(strict=True, reason="undeclared-status: missing summary factor; #1573")),
])
def test_pin_experiments_core_final_branches(candidate, series_study, authed_client):
    """Pin the request branches minimized by the final property sweep."""
    key, body, query = FINAL_BRANCH_REQUESTS[candidate]
    operation = next(op for op in OPERATIONS if operation_key(op) == key)
    client = authed_client(series_study)
    client.headers.update(authorized_headers(series_study.actor))
    headers = {**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4()),
               "If-Match": client.get(f"/api/experiments/{series_study.experiment_id}").headers["ETag"]}
    kwargs = {"body": body, "media_type": "application/json"} if body is not None else {}
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id),
                         "run_id": str(series_study.run_ids[0])},
        query=query, headers=headers, **kwargs,
    )
    check_case(case, client)
