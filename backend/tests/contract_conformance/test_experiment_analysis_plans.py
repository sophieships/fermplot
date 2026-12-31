"""Golden-contract coverage for visible and hidden analysis plan paths."""

import pytest

from tests.contract_conformance._harness import (
    authorized_headers,
    missing_refusals,
    operation_key,
    registered,
    schema,
    send,
)

pytestmark = pytest.mark.integration
PATH = "/api/experiments/{experiment_id}/analysis-plan"
BODIES = {
    f"PUT {PATH}": {
        "document": {"schema_version": 1, "primary_question": "best_condition"},
        "change_reason": "protocol_update",
    },
    f"POST {PATH}/control-preview": {"units": [{"position": 1, "sample_role": "control"}]},
}


@pytest.mark.parametrize(
    "operation",
    [
        registered(schema[PATH]["get"]),
        registered(schema[PATH]["put"]),
        registered(schema[PATH + "/control-preview"]["post"]),
    ],
)
def test_analysis_plan_scope(operation, series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    rows = {"experiment_id": series_study.experiment_id}
    etag = client.get(f"/api/experiments/{series_study.experiment_id}", headers=headers)
    headers["If-Match"] = etag.headers["ETag"]
    key = operation_key(operation)

    answers = missing_refusals(client, headers, [operation], rows, BODIES)
    assert answers == dict.fromkeys(answers, (404, "not_found"))
    body = {"body": BODIES[key]} if operation.body else {}
    response = send(client, headers, key, path=rows, **body)
    assert response.status_code == 200, response.text
