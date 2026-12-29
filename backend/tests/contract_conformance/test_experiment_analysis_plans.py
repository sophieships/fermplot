"""Golden-contract coverage for visible and hidden analysis plan paths."""

from uuid import uuid4

import pytest

from tests.contract_conformance._harness import authorized_headers, check_case, registered, schema

pytestmark = pytest.mark.integration
PATH = "/api/experiments/{experiment_id}/analysis-plan"


@pytest.mark.parametrize(
    "operation",
    [
        registered(schema[PATH]["get"]),
        registered(schema[PATH]["put"]),
        registered(schema[PATH + "/control-preview"]["post"]),
    ],
)
@pytest.mark.parametrize("missing", [False, True])
def test_analysis_plan_scope(operation, missing, series_study, authed_client):
    client = authed_client(series_study)
    experiment_id = str(series_study.experiment_id)
    headers = authorized_headers(series_study.actor)
    kwargs = {}
    if operation.method == "put":
        headers["Idempotency-Key"] = str(uuid4())
        headers["If-Match"] = client.get(
            f"/api/experiments/{experiment_id}", headers=headers
        ).headers["ETag"]
        kwargs = {
            "body": {
                "document": {"schema_version": 1, "primary_question": "best_condition"},
                "change_reason": "protocol_update",
            },
            "media_type": "application/json",
        }
    if operation.method == "post":
        kwargs = {
            "body": {"units": [{"position": 1, "sample_role": "control"}]},
            "media_type": "application/json",
        }
    case = operation.Case(
        path_parameters={"experiment_id": str(uuid4()) if missing else experiment_id},
        headers=headers,
        **kwargs,
    )
    response = check_case(case, client)
    assert response.status_code == (404 if missing else 200)
    if missing:
        assert response.json()["detail"]["code"] == "not_found"
