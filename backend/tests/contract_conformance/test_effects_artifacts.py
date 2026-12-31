"""Contract cases for Effects evidence through the existing artifact operations."""

from uuid import uuid4

import pytest
from schemathesis.core import NOT_SET

from tests.analysis_plan_fixtures import effects_artifact_spec
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact, _detail
from tests.contract_conformance._harness import authorized_headers, refusal, send
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("enable_effects_artifacts")]


MATERIALIZATION = "GET /api/artifact-materializations/{materialization_id}"
MISSING = (404, "not_found")


def test_effects_evidence_conforms_on_every_artifact_operation(study, scalar_fixture):
    study.refresh(study.run_ids)
    spec = effects_artifact_spec(study)
    artifact = str(_created_artifact(study, spec))
    rows = {
        "artifact_id": artifact,
        "materialization_id": _detail(study, artifact)["head_materialization"]["id"],
    }
    headers = authorized_headers(scalar_fixture.actor)
    for key, body in (
        ("GET /api/artifact-kinds", NOT_SET),
        ("POST /api/artifacts/preview", {"spec": spec}),
        ("POST /api/artifacts", {"spec": spec}),
        ("GET /api/artifacts/{artifact_id}", NOT_SET),
        (MATERIALIZATION, NOT_SET),
        ("POST /api/artifacts/{artifact_id}/versions", {"spec": spec}),
        ("POST /api/artifacts/{artifact_id}/refresh", {}),
    ):
        etag = study.client.get(f"/api/artifacts/{artifact}").headers["ETag"]
        current = {**headers, "If-Match": etag}
        response = send(study.client, current, key, path=rows, body=body)
        assert response.status_code in (200, 201), (key, response.text)
        if "{" in key:
            assert refusal(send(study.client, current, key, body=body)) == MISSING, key


def test_effects_evidence_is_withheld_until_current_and_hidden_when_missing(study, scalar_fixture):
    headers = authorized_headers(scalar_fixture.actor)
    spec = effects_artifact_spec(study)
    preview = "POST /api/artifacts/preview"
    withheld = send(study.client, headers, preview, body={"spec": spec})
    assert refusal(withheld) == (409, "artifact_effects_results_not_current")
    absent = {"spec": {**spec, "response_id": str(uuid4())}}
    assert refusal(send(study.client, headers, preview, body=absent)) == MISSING
