"""Golden-contract requests on a real run, paired with missing-run pins 86 to 91."""

from uuid import uuid4

import pytest
from schemathesis.core import NOT_SET

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from tests.contract_conformance._harness import authorized_headers, check_case, schema

pytestmark = pytest.mark.integration

PATH = "/api/runs/{run_id}/solutions"
SOLUTION_PATH = PATH + "/{solution_id}"
ADDITIONS_PATH = SOLUTION_PATH + "/additions"
ADDITION_PATH = ADDITIONS_PATH + "/{addition_id}"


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


def _write(client, headers, method, path, *, body=None, **parameters):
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
    declared = _write(
        client, headers, "post", PATH, run_id=run_id, body={"name": "Feed", "lines": []}
    )
    assert declared.status_code == 201, declared.text
    solution_id = declared.json()["result"]["id"]
    replaced = _write(
        client,
        headers,
        "put",
        SOLUTION_PATH,
        run_id=run_id,
        solution_id=solution_id,
        body={"name": "Feed lot 2", "lines": []},
    )
    removed = _write(
        client, headers, "delete", SOLUTION_PATH, run_id=run_id, solution_id=solution_id
    )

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
        SOLUTION_PATH,
        run_id=run_id,
        solution_id=str(uuid4()),
        body={"name": "Feed", "lines": []} if method == "put" else None,
    )

    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_addition_commands(solution_client):
    client, headers, run_id = solution_client
    declared = _write(
        client, headers, "post", PATH, run_id=run_id, body={"name": "Batch medium", "lines": []}
    )
    assert declared.status_code == 201, declared.text
    assert declared.json()["result"]["data_revision"] == "1"
    solution_id = declared.json()["result"]["id"]
    added = _write(
        client,
        headers,
        "post",
        ADDITIONS_PATH,
        run_id=run_id,
        solution_id=solution_id,
        body={"time_hours": 0, "amount": 1, "unit": "L"},
    )
    assert added.status_code == 201, added.text
    addition_id = added.json()["result"]["id"]
    assert added.json()["result"] == {
        "kind": "run_solution_addition",
        "id": addition_id,
        "data_revision": "2",
    }

    removed = _write(
        client,
        headers,
        "delete",
        ADDITION_PATH,
        run_id=run_id,
        solution_id=solution_id,
        addition_id=addition_id,
    )

    assert removed.status_code == 200, removed.text
    assert removed.json()["result"] == {
        "kind": "run_solution_addition",
        "id": addition_id,
        "data_revision": "3",
    }
