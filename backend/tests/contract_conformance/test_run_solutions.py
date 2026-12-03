"""Golden-contract requests on a real run, paired with missing-run pins 86 to 89."""

from uuid import uuid4

import pytest
from schemathesis.core import NOT_SET

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from tests.contract_conformance._harness import authorized_headers, check_case, schema

pytestmark = pytest.mark.integration

PATH = "/api/runs/{run_id}/solutions"
SOLUTION_PATH = PATH + "/{solution_id}"


@pytest.fixture
def solution_client(series_study, authed_client, principal_factory):
    actor = principal_factory(
        "admin",
        id=WORKSPACE_ADMIN_USER_ID,
        principal_type="user",
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    return (
        authed_client(series_study, actor),
        authorized_headers(actor),
        str(series_study.run_ids[0]),
    )


def test_pin_solutions(solution_client):
    client, headers, run_id = solution_client
    response = check_case(
        schema[PATH]["get"].Case(path_parameters={"run_id": run_id}, headers=headers),
        client,
    )

    assert (response.status_code, response.json()) == (200, {"run_id": run_id, "solutions": []})


def _write(client, headers, method, run_id, *, solution_id=None, body=None):
    path = PATH if solution_id is None else SOLUTION_PATH
    parameters = {"run_id": run_id}
    if solution_id is not None:
        parameters["solution_id"] = solution_id
    return check_case(
        schema[path][method].Case(
            path_parameters=parameters,
            headers={**headers, "Idempotency-Key": str(uuid4())},
            body=NOT_SET if body is None else body,
            media_type=None if body is None else "application/json",
        ),
        client,
    )


def test_pin_solution_commands(solution_client):
    client, headers, run_id = solution_client
    declared = _write(client, headers, "post", run_id, body={"name": "Feed", "lines": []})
    assert declared.status_code == 201, declared.text
    solution_id = declared.json()["result"]["id"]
    replaced = _write(
        client,
        headers,
        "put",
        run_id,
        solution_id=solution_id,
        body={"name": "Feed lot 2", "lines": []},
    )
    removed = _write(client, headers, "delete", run_id, solution_id=solution_id)

    for response, status, revision in (
        (declared, 201, "1"),
        (replaced, 200, "2"),
        (removed, 200, "3"),
    ):
        assert response.status_code == status, response.text
        assert response.json()["result"] == {
            "kind": "run_solution",
            "id": solution_id,
            "data_revision": revision,
        }


@pytest.mark.parametrize("method", ["put", "delete"])
def test_pin_missing_solution(solution_client, method):
    client, headers, run_id = solution_client
    response = _write(
        client,
        headers,
        method,
        run_id,
        solution_id=str(uuid4()),
        body={"name": "Feed", "lines": []} if method == "put" else None,
    )

    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})
