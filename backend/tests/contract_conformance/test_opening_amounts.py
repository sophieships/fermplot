"""Opening declaration removals against the golden response schemas."""

import pytest

from tests.contract_conformance._harness import (
    authorized_headers,
    operation_key,
    refusal,
    registered,
    schema,
    send,
)

pytestmark = pytest.mark.integration

RUN = "/api/runs/{run_id}/opening-amounts/{species}"
EXPERIMENT = "/api/experiments/{experiment_id}/opening-amounts/{species}"


@pytest.mark.parametrize(
    "operation", [registered(schema[path]["delete"]) for path in (RUN, EXPERIMENT)]
)
def test_remove_opening_amount(operation, series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    parent, target = (
        ("run_id", series_study.run_ids[0])
        if operation.path == RUN
        else ("experiment_id", series_study.experiment_id)
    )
    seed = send(
        client,
        headers,
        "PUT " + operation.path.removesuffix("/{species}"),
        path={parent: target},
        body={"species": "product", "reason": "Absent from the starting medium."},
    )
    assert seed.status_code == 200, seed.text

    key = operation_key(operation)
    for path in ({"species": "product"}, {parent: target, "species": "glucose"}):
        assert refusal(send(client, headers, key, path=path)) == (404, "not_found"), path
    removed = send(client, headers, key, path={parent: target, "species": "product"})
    assert removed.status_code == 200, removed.text
    assert removed.json()["result"]["id"] == str(target)
