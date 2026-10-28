"""Golden-contract requests for run discovery, reads and scoped commands."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from app.models.domain import Run
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    schema,
    settings,
)

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="runs")


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_runs(operation, series_study, authed_client, ids, principal_factory):
    actor = principal_factory(
        "admin", id=WORKSPACE_ADMIN_USER_ID, principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    client = authed_client(series_study, actor)
    headers = authorized_headers(actor)
    identifiers = ids(series_study)
    if any(parameter.name == "phase_id" for parameter in operation.path_parameters):
        phase = client.post(
            f"/api/runs/{series_study.run_ids[0]}/phases",
            headers={**headers, "Idempotency-Key": str(uuid4())},
            json={"phase_type": "production", "start_time_hours": 0},
        )
        assert phase.status_code == 201, phase.text
        identifiers.update(ids(series_study, phase_id=phase.json()["result"]["id"]))

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if case.method == "DELETE":
            with Session(series_study.engine) as db:
                target = Run(
                    id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name="Disposable conformance run", status="completed", timezone="UTC",
                )
                db.add(target)
                db.commit()
                case.path_parameters["run_id"] = str(target.id)

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        known = ()
        if operation.method == "get" and operation.path == "/api/runs/{run_id}":
            known = (("undeclared-status", lambda case, response: (
                case.path_parameters["run_id"] == identifiers["run_id"][1]
                and response.status_code == 404
                and response.json() == {"detail": {"code": "not_found"}}
            )),)
        check_case(case, client, known=known)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


@pytest.mark.xfail(
    strict=True,
    reason="contract-conformance undeclared-status: missing run returns undeclared 404; issue TBD",
)
def test_pin_runs_missing_detail(series_study, authed_client):
    operation = schema["/api/runs/{run_id}"]["get"]
    case = operation.Case(
        path_parameters={"run_id": "9fa9e95b-aba9-4abe-b020-6b62ae92b7d9"},
        headers=authorized_headers(series_study.actor),
    )
    response = authed_client(series_study).get(case.formatted_path, headers=case.headers)
    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "not_found"}}
    check_case(case, authed_client(series_study))
