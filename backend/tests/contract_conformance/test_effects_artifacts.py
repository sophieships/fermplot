"""Contract cases for Effects evidence through the existing artifact operations."""

from uuid import uuid4

import pytest

from tests.analysis_plan_fixtures import effects_artifact_spec
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact, _detail
from tests.contract_conformance._harness import authorized_headers, check_case, registered, schema
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("enable_effects_artifacts")]


@pytest.mark.parametrize(
    "operation",
    [
        registered(schema["/api/artifact-kinds"]["get"]),
        registered(schema["/api/artifacts/preview"]["post"]),
        registered(schema["/api/artifacts"]["post"]),
        registered(schema["/api/artifacts/{artifact_id}"]["get"]),
        registered(schema["/api/artifacts/{artifact_id}/versions"]["post"]),
        registered(schema["/api/artifacts/{artifact_id}/refresh"]["post"]),
        registered(schema["/api/artifact-materializations/{materialization_id}"]["get"]),
    ],
)
def test_effects_evidence_contract(operation, study, scalar_fixture):
    study.refresh(study.run_ids)
    spec = effects_artifact_spec(study)
    artifact = str(_created_artifact(study, spec))
    materialization = _detail(study, artifact)["head_materialization"]["id"]
    ids = {"artifact_id": artifact, "materialization_id": materialization}
    path = {parameter.name: ids[parameter.name] for parameter in operation.path_parameters}
    headers = {
        **authorized_headers(scalar_fixture.actor),
        "If-Match": study.client.get(f"/api/artifacts/{artifact}").headers["ETag"],
    }
    body = {} if operation.path.endswith("/refresh") else {"spec": spec}

    def request(parameters):
        return check_case(
            operation.Case(
                headers={**headers, "Idempotency-Key": str(uuid4())},
                path_parameters=parameters,
                **(
                    {"body": body, "media_type": "application/json"}
                    if operation.method == "post"
                    else {}
                ),
            ),
            study.client,
        )

    assert request(path).status_code in (200, 201)
    for name in path:
        missing = request({**path, name: str(uuid4())})
        assert missing.status_code == 404
        assert missing.json() == {"detail": {"code": "not_found"}}


def test_effects_withheld_and_hidden_response_contract(study, scalar_fixture):
    operation = schema["/api/artifacts/preview"]["post"]
    spec = effects_artifact_spec(study)

    def preview(spec):
        return check_case(
            operation.Case(
                headers=authorized_headers(scalar_fixture.actor),
                body={"spec": spec},
                media_type="application/json",
            ),
            study.client,
        )

    withheld = preview(spec)
    assert withheld.status_code == 409
    assert withheld.json()["detail"]["code"] == "artifact_effects_results_not_current"
    missing = preview({**spec, "response_id": str(uuid4())})
    assert missing.status_code == 404
    assert missing.json() == {"detail": {"code": "not_found"}}
