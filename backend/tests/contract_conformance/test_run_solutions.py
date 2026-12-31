"""Golden-contract requests for the solutions and additions of a real run."""

import pytest

from tests.contract_conformance._harness import authorized_headers, send

pytestmark = pytest.mark.integration

PATH = "/api/runs/{run_id}/solutions"
SOLUTION_PATH = PATH + "/{solution_id}"
ADDITIONS_PATH = SOLUTION_PATH + "/additions"
ADDITION_PATH = ADDITIONS_PATH + "/{addition_id}"


def test_each_solution_command_answers_the_next_data_revision(series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    path = {"run_id": str(series_study.run_ids[0])}
    revisions = []

    def command(key, status, body=None):
        kwargs = {} if body is None else {"body": body}
        response = send(client, headers, key, path=path, **kwargs)
        assert response.status_code == status, response.text
        result = response.json()["result"]
        revisions.append((result["kind"], result["data_revision"]))
        return result["id"]

    empty = send(client, headers, f"GET {PATH}", path=path)
    assert (empty.status_code, empty.json()) == (200, {**path, "solutions": []})

    path["solution_id"] = command(f"POST {PATH}", 201, {"name": "Feed", "lines": []})
    replaced = command(f"PUT {SOLUTION_PATH}", 200, {"name": "Feed lot 2", "lines": []})
    path["addition_id"] = command(
        f"POST {ADDITIONS_PATH}", 201, {"time_hours": 0, "amount": 1, "unit": "L"}
    )
    withdrawn = command(f"DELETE {ADDITION_PATH}", 200)
    removed = command(f"DELETE {SOLUTION_PATH}", 200)

    assert {replaced, removed} == {path["solution_id"]}
    assert withdrawn == path["addition_id"]
    assert revisions == [
        ("run_solution", "1"),
        ("run_solution", "2"),
        ("run_solution_addition", "3"),
        ("run_solution_addition", "4"),
        ("run_solution", "5"),
    ]
