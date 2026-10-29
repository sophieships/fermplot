"""Golden-contract coverage for experiment design and retained milestones."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.models.domain import Run

from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    body_is_invalid,
    check_case,
    operations,
    operation_key,
    registered,
    settings,
)
from tests.planning_fixtures import _design_edit, _design_seed, _transition

pytestmark = pytest.mark.integration
OPERATIONS = [
    op for op in operations(tag="experiments")
    if any(f"/{part}" in op.path for part in (
        "conditions", "design-units", "factors", "matrix", "reference-runs",
        "completion-snapshots",
    ))
]


@pytest.fixture
def design_world(series_study, authed_client):
    client = authed_client(series_study)
    experiment_id, factors, units = _design_seed(client)
    assigned = _design_edit(client, experiment_id, "conditions", {"assignments": [{
        "unit_id": units[0]["id"], "factor_id": factors[0]["id"],
        "kind": "planned", "value_numeric": "7.2",
    }]})
    assert assigned.status_code == 200, assigned.text
    referenced = client.post(
        f"/api/experiments/{experiment_id}/reference-runs",
        headers={
            **authorized_headers(series_study.actor),
            "Idempotency-Key": str(uuid4()),
            "If-Match": client.get(f"/api/experiments/{experiment_id}").headers["ETag"],
        },
        json={"run_id": str(series_study.run_ids[0]), "label": "Reference", "position": 1},
    )
    assert referenced.status_code == 200, referenced.text
    completed = _transition(client, series_study.experiment_id, {
        "action": "complete", "conclusion": "Observed completion.",
        "acknowledge_incomplete": True, "reason": "No authored responses.",
    })
    assert completed.status_code == 200, completed.text
    snapshots = client.get(
        f"/api/experiments/{series_study.experiment_id}/completion-snapshots"
    )
    assert snapshots.status_code == 200, snapshots.text
    return client, experiment_id, snapshots.json()["snapshots"][0]["id"]


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_experiments_design(operation, series_study, design_world, ids):
    client, experiment_id, snapshot_id = design_world
    snapshot_operation = "/completion-snapshots" in operation.path
    identifiers = ids(
        series_study,
        experiment_id=series_study.experiment_id if snapshot_operation else experiment_id,
        snapshot_id=snapshot_id,
    )
    headers = authorized_headers(series_study.actor)
    existing_ids = {values[0] for values in identifiers.values()} | {
        str(experiment_id), str(series_study.experiment_id),
        *(str(run_id) for run_id in series_study.run_ids),
    }
    for resource in ("factors", "design-units", "conditions"):
        existing_ids.update(_reference_ids(client.get(
            f"/api/experiments/{experiment_id}/{resource}"
        ).json()))
    response_ids = set()
    home_run_ids = set()
    if operation.path.endswith("/matrix"):
        responses = client.get(f"/api/experiments/{experiment_id}/responses")
        assert responses.status_code == 200, responses.text
        response_ids = {row["id"] for row in responses.json()["responses"]}
        with Session(series_study.engine) as db:
            home_run_ids = {str(run_id) for run_id in db.scalars(select(Run.id).where(
                Run.workspace_id == active_workspace(series_study.actor).id,
                Run.experiment_id == experiment_id,
            ))}
    known = (
        ("undeclared-status", lambda case, response: _missing_resource(case, response, existing_ids)),
        ("undeclared-status", lambda case, response: _missing_matrix_reference(
            case, response, {str(series_study.run_ids[0])}, response_ids, home_run_ids,
        )),
        *KNOWN,
    )

    def prepare(case, client):
        if case.method.upper() in {"POST", "PUT"}:
            case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
            parent = case.path_parameters["experiment_id"]
            response = client.get(f"/api/experiments/{parent}")
            if response.status_code == 200:
                case.headers["If-Match"] = response.headers["ETag"]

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
    missing()
    if any(body.is_negatable for body in operation.body):
        invalid()



def _reference_ids(value):
    if isinstance(value, dict):
        identifiers = set()
        for key, item in value.items():
            if (key == "id" or key.endswith(("_id", "_ids"))) and isinstance(item, str):
                identifiers.add(item)
            identifiers.update(_reference_ids(item))
        return identifiers
    if isinstance(value, list):
        return set().union(*(_reference_ids(item) for item in value))
    return set()


def _missing_resource(case, response, existing_ids):
    if response.status_code != 404 or response.json() != {"detail": {"code": "not_found"}}:
        return False
    references = _reference_ids(case.path_parameters or {})
    references.update(_reference_ids(case.query or {}))
    references.update(_reference_ids(case.body))
    return bool(references - existing_ids)


def _missing_matrix_reference(case, response, reference_ids, response_ids, home_run_ids):
    query = case.query or {}
    missing = set(query.get("reference_run_ids") or []) - reference_ids
    missing.update(set(query.get("response_ids") or []) - response_ids)
    selected_references = set(query.get("reference_run_ids") or []) & reference_ids
    missing.update(set(query.get("run_ids") or []) - (home_run_ids | selected_references))
    return (
        case.method == "GET"
        and case.operation.path == "/api/experiments/{experiment_id}/matrix"
        and response.status_code == 404
        and response.json() == {"detail": {"code": "not_found"}}
        and bool(missing)
    )


def _offset_overflow(case, response):
    if case.method != "GET" or case.operation.path not in OFFSET_ISSUES or response.status_code != 500 or response.text != "Internal Server Error":
        return False
    name = "pin_offset" if "{snapshot_id}" in case.operation.path else "offset"
    return int((case.query or {}).get(name, 0)) > 9223372036854775807


def _custom_validation(case, response):
    if response.status_code != 422:
        return False
    detail = response.json().get("detail")
    if not isinstance(detail, dict):
        return False
    code = detail.get("code")
    if operation_key(case.operation) in BATCH_VALIDATION_OPERATIONS:
        return code == "design_validation_failed" and isinstance(detail.get("errors"), list)
    if case.operation.path.endswith("/design-units"):
        query = case.query or {}
        return code == "unit_filter_conflict" and query.get("unit_id") is not None and query.get("unit_ids") is not None
    if not case.operation.path.endswith("/matrix"):
        return False
    if code == "invalid_matrix_selection":
        return True
    query = case.query or {}
    return response.json() == {"detail": {"code": "matrix_sort_response_not_selected"}} and query.get("sort_response_id") is not None and query["sort_response_id"] not in (query.get("response_ids") or [])


BATCH_VALIDATION_OPERATIONS = {
    operation_key(op) for op in OPERATIONS if op.method in {"put", "post"}
}
def _malformed_json(case, response):
    return (
        operation_key(case.operation) in BATCH_VALIDATION_OPERATIONS
        and isinstance(case.body, bytes)
        and body_is_invalid(case)
        and response.status_code == 400
        and response.json() == {"detail": "There was an error parsing the body"}
    )


KNOWN = (
    ("undeclared-status", _malformed_json),
    ("server-error", _offset_overflow),
    ("undeclared-status", _offset_overflow),
    ("body-schema", _custom_validation),
)


def _pin_case(operation, series_study, design_world, *, query=None, body=None, missing=False):
    client, experiment_id, snapshot_id = design_world
    parent = series_study.experiment_id if "/completion-snapshots" in operation.path else experiment_id
    paths = {"experiment_id": str(uuid4()) if missing else str(parent)}
    if "{snapshot_id}" in operation.path:
        paths["snapshot_id"] = str(snapshot_id)
    if "{run_id}" in operation.path:
        paths["run_id"] = str(series_study.run_ids[0])
    headers = authorized_headers(series_study.actor)
    headers.update({
        "Idempotency-Key": str(uuid4()),
        "If-Match": client.get(f"/api/experiments/{parent}").headers["ETag"],
    })
    values = dict(path_parameters=paths, headers=headers, query=query)
    if operation.body:
        values.update(body=body, media_type="application/json")
    return operation.Case(**values), client


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing resources return undocumented 404; #1573")
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_pin_design_missing_resource(operation, series_study, design_world):
    body = None
    if operation.method == "put":
        if operation.path.endswith("/conditions"):
            body = {"assignments": [{"unit_id": str(uuid4()), "factor_id": str(uuid4()), "kind": "planned", "clear": True}]}
        else:
            key = "factors" if operation.path.endswith("/factors") else "units"
            body = {key: [{"id": str(uuid4()), "retire": True}]}
    elif operation.path.endswith("/reference-runs") and operation.method == "post":
        body = {"run_id": str(series_study.run_ids[0]), "label": "Reference", "position": 1}
    elif operation.method == "post":
        body = {}
    case, client = _pin_case(operation, series_study, design_world, body=body, missing=True)
    check_case(case, client)


OFFSET_ISSUES = {
    "/api/experiments/{experiment_id}/completion-snapshots": 1568,
    "/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}": 1564,
    "/api/experiments/{experiment_id}/conditions": 1565,
    "/api/experiments/{experiment_id}/design-units": 1567,
    "/api/experiments/{experiment_id}/factors": 1566,
    "/api/experiments/{experiment_id}/reference-runs": 1569,
}


@pytest.mark.parametrize("operation", [
    registered(op, marks=pytest.mark.xfail(
        strict=True,
        reason=f"contract-conformance server-error: PostgreSQL offset exceeds bigint; #{OFFSET_ISSUES[op.path]}",
    ))
    for op in OPERATIONS if op.method == "get" and op.path in OFFSET_ISSUES
])
def test_pin_design_offset_overflow(operation, series_study, design_world):
    name = "pin_offset" if "{snapshot_id}" in operation.path else "offset"
    case, client = _pin_case(operation, series_study, design_world, query={name: 9223372036854775808})
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: batch validation detail is an object; #1571")
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS if op.method == "put" or (op.method == "post" and op.path.endswith("/reference-runs"))])
def test_pin_design_batch_validation(operation, series_study, design_world):
    if operation.method == "put":
        key = "assignments" if operation.path.endswith("/conditions") else "factors" if operation.path.endswith("/factors") else "units"
        body = {key: [{}]}
    else:
        body = {"run_id": str(series_study.run_ids[0]), "label": "Reference", "position": 1.0}
    case, client = _pin_case(operation, series_study, design_world, body=body)
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: filter conflict detail is an object; #1572")
def test_pin_design_unit_filter_conflict(series_study, design_world):
    operation = next(op for op in OPERATIONS if op.method == "get" and op.path.endswith("/design-units"))
    case, client = _pin_case(operation, series_study, design_world, query={"unit_id": str(uuid4()), "unit_ids": [str(uuid4())]})
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: matrix selection detail is an object; #1570")
def test_pin_design_matrix_selection(series_study, design_world):
    operation = next(op for op in OPERATIONS if op.path.endswith("/matrix"))
    case, client = _pin_case(operation, series_study, design_world, query={"factor_version_ids": ""})
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: reference removal validation detail is an object; #1571")
def test_pin_design_reference_remove_validation(series_study, design_world):
    operation = next(op for op in OPERATIONS if op.path.endswith("/{run_id}/remove"))
    case, client = _pin_case(operation, series_study, design_world, body={"unknown": True})
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: malformed JSON parser returns 400; #1561")
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS if operation_key(op) in BATCH_VALIDATION_OPERATIONS])
def test_pin_design_malformed_json(operation, series_study, design_world):
    case, client = _pin_case(operation, series_study, design_world, body=b"\x80")
    check_case(case, client, invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: unselected sort response detail is an object; #1570")
def test_pin_design_matrix_sort_response(series_study, design_world):
    operation = next(op for op in OPERATIONS if op.path.endswith("/matrix"))
    case, client = _pin_case(operation, series_study, design_world, query={
        "sort_response_id": "00000000-0000-0000-0000-000000000001",
    })
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing matrix reference returns 404; #1573")
def test_pin_design_matrix_missing_reference(series_study, design_world):
    operation = next(op for op in OPERATIONS if op.path.endswith("/matrix"))
    case, client = _pin_case(operation, series_study, design_world, query={
        "reference_run_ids": ["00000000-0000-0000-0000-000000000001"],
    })
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing matrix response returns 404; #1573")
def test_pin_design_matrix_missing_response(series_study, design_world):
    operation = next(op for op in OPERATIONS if op.path.endswith("/matrix"))
    case, client = _pin_case(operation, series_study, design_world, query={
        "response_ids": [str(uuid4())],
    })
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing matrix run returns 404; #1573")
def test_pin_design_matrix_missing_run(series_study, design_world):
    operation = next(op for op in OPERATIONS if op.path.endswith("/matrix"))
    case, client = _pin_case(operation, series_study, design_world, query={
        "run_ids": [str(uuid4())],
    })
    check_case(case, client)
