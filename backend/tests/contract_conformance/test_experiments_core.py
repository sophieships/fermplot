"""Golden-contract requests for experiment discovery and core commands."""

from functools import partial
from uuid import uuid4

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st
from schemathesis.core import NOT_SET

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID, membership_id
from tests.artifact_fixtures import build_study
from tests.contract_conformance._experiments_core_cases import (
    PADDED_BOUND_PINS,
    _not_found,
    exceeds_bound_only_by_padding,
)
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

pytestmark = pytest.mark.integration
PATHS = {
    "/api/experiments",
    "/api/experiments/facets",
    "/api/experiments/move-runs",
    "/api/experiments/owners",
    "/api/experiments/{experiment_id}",
    "/api/experiments/{experiment_id}/activity",
    "/api/experiments/{experiment_id}/duplicate",
    "/api/experiments/{experiment_id}/effects",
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
        "admin",
        id=WORKSPACE_ADMIN_USER_ID,
        principal_type="user",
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
                    client,
                    series_study.engine,
                    actor,
                    series_study.catalogue,
                    tmp_path,
                )
                case.path_parameters.update(
                    experiment_id=str(target.experiment_id),
                    run_id=str(target.run_ids[0]),
                )
            else:
                created = client.post(
                    "/api/experiments",
                    headers={**headers, "Idempotency-Key": str(uuid4())},
                    json={"name": "Conformance target", "experiment_type": "optimization"},
                )
                assert created.status_code == 201, created.text
                case.path_parameters["experiment_id"] = created.json()["result"]["id"]
        if any(header.name.lower() == "if-match" for header in operation.headers):
            target = case.path_parameters["experiment_id"]
            case.headers["If-Match"] = client.get(
                f"/api/experiments/{target}",
                headers=headers,
            ).headers["ETag"]

    not_found = partial(_not_found, identifiers=identifiers, engine=series_study.engine)

    @settings
    @given(case=cases(operation, identifiers, headers=headers), real_references=st.booleans())
    def valid(case, real_references):
        if real_references and isinstance(case.body, dict):
            if case.body.get("owner_membership_id") is not None:
                case.body["owner_membership_id"] = str(
                    membership_id(actor.id, DEVELOPMENT_SANDBOX_ID)
                )
            if case.body.get("predecessor_id") is not None:
                case.body["predecessor_id"] = str(series_study.experiment_id)
        if real_references and isinstance((case.query or {}).get("run_ids"), list):
            case.query["run_ids"] = [str(series_study.run_ids[0])]
        check_case(case, client, prepare=prepare, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        check_case(case, client, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        assume(not exceeds_bound_only_by_padding(case))
        check_case(case, client, invalid_body=True, prepare=prepare, not_found=not_found)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


class PaddedTextAccepted(Exception):
    """The API accepted text over its published bound (#125)."""


@pytest.mark.xfail(
    strict=True,
    raises=PaddedTextAccepted,
    reason="#125 text bounds are checked after trimming, not on the submitted string",
)
@pytest.mark.parametrize("key", PADDED_BOUND_PINS)
def test_pin_experiments_core_padded_bound(key, series_study, authed_client):
    operation = next(op for op in OPERATIONS if operation_key(op) == key)
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    current = client.get(f"/api/experiments/{series_study.experiment_id}", headers=headers)
    case = operation.Case(
        path_parameters={"experiment_id": str(series_study.experiment_id)},
        body=PADDED_BOUND_PINS[key],
        media_type="application/json",
        headers={**headers, "Idempotency-Key": str(uuid4()), "If-Match": current.headers["ETag"]},
    )
    response = check_case(case, client)
    if response.is_success:
        raise PaddedTextAccepted(key)
    assert response.status_code == 422


MISSING = str(uuid4())
NEW = {"name": "Conformance", "experiment_type": "other"}
CHANGE = {"change_reason": "correction"}
BODIES = {
    "PATCH /api/experiments/{experiment_id}": {**NEW, **CHANGE},
    "POST /api/experiments/{experiment_id}/duplicate": {"name": "Conformance"},
    "POST /api/experiments/{experiment_id}/runs": {
        "bindings": [{"run_id": MISSING, "unit_id": MISSING}]
    },
    "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign": {"reason": "Conformance"},
    "POST /api/experiments/{experiment_id}/transitions": {"action": "start"},
}
MOVE = {
    "run_id": MISSING,
    "unit_id": MISSING,
    "expected_home_experiment_id": None,
    "experiment_id": MISSING,
}
MISSING_REFERENCES = [
    ("GET", "/export", {"completion_snapshot_id": MISSING}, None),
    ("GET", "/export", {"unit_ids": [MISSING]}, None),
    ("GET", "/summary", {"reference_run_ids": [MISSING]}, None),
    ("GET", "/summary", {"run_ids": [MISSING]}, None),
    ("GET", "/summary", {"response_ids": [MISSING]}, None),
    ("GET", "/summary", {"condition_kind": "planned", "factor_id": MISSING}, None),
    ("GET", "/summary", {"condition_kind": "recorded", "factor_id": MISSING}, None),
    ("GET", "/effects", {"response_ids": [MISSING]}, None),
    ("POST", "/runs", None, BODIES["POST /api/experiments/{experiment_id}/runs"]),
    ("POST", "/duplicate", None, {"name": "0", "owner_membership_id": MISSING}),
    ("POST", "/duplicate", None, {"name": "0", "unit_ids": [MISSING]}),
    ("POST", "/duplicate", None, {"name": "0", "sample_role_overrides": {MISSING: "blank"}}),
    ("PATCH", "", None, {"owner_membership_id": MISSING, **CHANGE}),
    ("PATCH", "", None, {"predecessor_id": MISSING, **CHANGE}),
]


@pytest.fixture
def experiment_requests(series_study, authed_client):
    """Return the client, its headers with a current ETag, and the study's rows."""
    client = authed_client(series_study)
    client.headers.update(authorized_headers(series_study.actor))
    rows = {"experiment_id": series_study.experiment_id, "run_id": series_study.run_ids[0]}
    etag = client.get(f"/api/experiments/{series_study.experiment_id}").headers["ETag"]
    return client, {**authorized_headers(series_study.actor), "If-Match": etag}, rows


def _body(value):
    return NOT_SET if value is None else value


def test_experiment_requests_for_a_missing_row_answer_not_found(experiment_requests):
    """An absent resource or an invisible authored reference answers 404."""
    client, headers, rows = experiment_requests
    answers = missing_refusals(client, headers, OPERATIONS, rows, BODIES)
    for method, suffix, query, body in MISSING_REFERENCES:
        key = f"{method} /api/experiments/{{experiment_id}}{suffix}"
        response = send(client, headers, key, path=rows, query=query, body=_body(body))
        answers[key, str(query or body)] = refusal(response)
    for key, body in (
        ("POST /api/experiments", {**NEW, "owner_membership_id": MISSING}),
        ("POST /api/experiments", {**NEW, "predecessor_id": MISSING}),
        ("POST /api/experiments/move-runs", {"reason": "Conformance", "moves": [MOVE]}),
    ):
        answers[key, str(body)] = refusal(send(client, headers, key, body=body))

    assert answers == dict.fromkeys(answers, (404, "not_found"))


REFUSALS = [
    ("GET /api/experiments/owners", {"search": " "}, None, (422, "search_invalid")),
    ("GET /api/experiments/facets", {"search": " "}, None, (422, "search_invalid")),
    (
        "GET /api/experiments/{experiment_id}/summary",
        {"condition_kind": "planned"},
        None,
        (422, "invalid_summary_selection"),
    ),
    (
        "GET /api/experiments/{experiment_id}/export",
        {"factor_version_ids": ""},
        None,
        (422, "invalid_export_selection"),
    ),
    (
        "POST /api/experiments/{experiment_id}/duplicate",
        None,
        {"name": " "},
        (422, "design_validation_failed"),
    ),
    (
        "POST /api/experiments/{experiment_id}/transitions",
        None,
        {"action": "complete", "conclusion": " "},
        (422, "design_validation_failed"),
    ),
    (
        "POST /api/experiments/{experiment_id}/transitions",
        None,
        {"action": "complete", "conclusion": "Conformance"},
        (409, "completion_acknowledgment_required"),
    ),
    (
        "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
        None,
        {"reason": "\x85"},
        (422, "design_validation_failed"),
    ),
]


def test_experiment_refusals_conform(experiment_requests):
    client, headers, rows = experiment_requests
    for key, query, body, expected in REFUSALS:
        response = send(client, headers, key, path=rows, query=query, body=_body(body))
        assert refusal(response) == expected, (key, query, body)

    created = send(client, headers, "POST /api/experiments", body=NEW)
    assert created.status_code == 201, created.text
    planned = created.json()["result"]["id"]
    headers["If-Match"] = client.get(f"/api/experiments/{planned}").headers["ETag"]
    transition = send(
        client,
        headers,
        "POST /api/experiments/{experiment_id}/transitions",
        path={"experiment_id": planned},
        body={"action": "complete", "conclusion": "Conformance"},
    )
    assert refusal(transition) == (409, "experiment_transition_conflict")
