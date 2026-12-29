"""Golden-contract coverage for prediction in a visible or missing experiment."""

from uuid import uuid4

import pytest

from tests.analysis_plan_fixtures import refresh_effects_values
from tests.analysis_plan_fixtures import study as study
from tests.contract_conformance._harness import authorized_headers, check_case, registered, schema
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration
PATH = "/api/experiments/{experiment_id}/effects/prediction"


@pytest.mark.parametrize("operation", [registered(schema[PATH]["get"])])
@pytest.mark.parametrize("missing", [False, True])
def test_effects_prediction_scope(operation, missing, study, scalar_fixture):
    study.refresh(study.run_ids)
    effects = study.client.get(study.root + "/effects").json()
    response = effects["responses"][0]
    case = operation.Case(
        path_parameters={"experiment_id": str(uuid4() if missing else study.experiment_id)},
        query={
            "response_id": response["response_id"],
            "setting": [f"{effects['factor_ids']['Dose']}:6"],
        },
        headers=authorized_headers(scalar_fixture.actor),
    )
    result = check_case(case, study.client)
    assert result.status_code == (404 if missing else 200), result.text
    if missing:
        assert result.json()["detail"]["code"] == "not_found"
    else:
        assert result.json()["prediction"]["support"]["status"] == "untested"


@pytest.mark.parametrize(
    "operation", [registered(schema["/api/experiments/{experiment_id}/effects/equipment"]["post"])]
)
@pytest.mark.parametrize("study", [("raw", "maximize")], indirect=True)
def test_effects_equipment_scope(operation, study, scalar_fixture):
    study.refresh(study.run_ids)
    effects = study.client.get(study.root + "/effects").json()
    target = effects["responses"][0]["response_id"]
    case = operation.Case(
        path_parameters={"experiment_id": str(study.experiment_id)},
        body={
            "response_id": target,
            "inputs_digest": effects["equipment"][target]["inputs_digest"],
            "setting": {effects["factor_ids"]["Dose"]: {"value": "6", "half_width": "0.1"}},
        },
        media_type="application/json",
        headers=authorized_headers(scalar_fixture.actor),
    )
    result = check_case(case, study.client)
    assert result.status_code == 200, result.text
    assert result.json()["result"]["tolerance"]["status"] == "pass"


CONFIRMATIONS = "/api/experiments/{experiment_id}/effects/confirmations"


@pytest.mark.parametrize(
    "operation", [registered(schema[CONFIRMATIONS][method]) for method in ("post", "get")]
)
def test_confirmation_scope(operation, study, scalar_fixture):
    refresh_effects_values(study, [2.9, 3.1, 3.1, 2.9])
    effects = study.client.get(study.root + "/effects").json()
    query = {
        "response_id": effects["responses"][0]["response_id"],
        "setting": [f"{effects['factor_ids']['Dose']}:6"],
    }
    read = study.client.get(study.root + "/effects/prediction", params=query)
    headers = authorized_headers(scalar_fixture.actor)
    command = {
        "body": {
            **query,
            "review_digest": read.json()["confirmation"]["review_digest"],
            "position": 5,
        },
        "media_type": "application/json",
    }
    key = {"Idempotency-Key": str(uuid4()), "If-Match": read.headers["ETag"]}
    if operation.method == "get":
        saved = study.client.post(
            study.root + "/effects/confirmations", headers=key, json=command["body"]
        )
        assert saved.status_code == 200, saved.text
        command = {}
    else:
        headers.update(key)
    for identity, expected in ((uuid4(), 404), (study.experiment_id, 200)):
        case = operation.Case(
            path_parameters={"experiment_id": str(identity)}, headers=headers, **command
        )
        result = check_case(case, study.client)
        assert result.status_code == expected, result.text
