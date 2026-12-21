"""Golden-contract coverage for prediction in a visible or missing experiment."""

from uuid import uuid4

import pytest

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
