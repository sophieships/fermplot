"""Golden-contract coverage for a retained Effects capture."""

from uuid import uuid4

import pytest

from tests.analysis_plan_fixtures import study as study
from tests.contract_conformance._harness import authorized_headers, check_case, registered, schema
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration
PATH = "/api/experiments/{experiment_id}/effects/captures/{capture_id}"


@pytest.mark.parametrize("operation", [registered(schema[PATH]["get"])])
@pytest.mark.parametrize("missing", [None, "experiment_id", "capture_id"])
def test_effects_capture_scope(operation, missing, study, scalar_fixture):
    study.refresh(study.run_ids)
    study.write(
        "POST",
        "/transitions",
        {
            "action": "complete",
            "conclusion": "Retained Effects",
            "acknowledge_incomplete": True,
            "reason": "Reference has no result",
        },
    )
    snapshots = study.client.get(study.root + "/completion-snapshots").json()["snapshots"]
    snapshot = study.client.get(f"{study.root}/completion-snapshots/{snapshots[0]['id']}").json()
    capture_id = snapshot["effects_captures"][0]["id"]
    path = {"experiment_id": str(study.experiment_id), "capture_id": capture_id}
    if missing:
        path[missing] = str(uuid4())
    case = operation.Case(path_parameters=path, headers=authorized_headers(scalar_fixture.actor))
    response = check_case(case, study.client)
    assert response.status_code == (404 if missing else 200)
    if missing:
        assert response.json()["detail"]["code"] == "not_found"
