"""Golden-contract coverage for a retained Effects capture."""

import pytest

from tests.analysis_plan_fixtures import study as study
from tests.contract_conformance._harness import (
    authorized_headers,
    missing_refusals,
    operation_key,
    registered,
    schema,
    send,
)
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration
PATH = "/api/experiments/{experiment_id}/effects/captures/{capture_id}"


@pytest.mark.parametrize("operation", [registered(schema[PATH]["get"])])
def test_effects_capture_scope(operation, study, scalar_fixture):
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
    headers = authorized_headers(scalar_fixture.actor)
    rows = {"experiment_id": study.experiment_id, "capture_id": capture_id}

    read = send(study.client, headers, operation_key(operation), path=rows)
    assert read.status_code == 200, read.text
    answers = missing_refusals(study.client, headers, [operation], rows, {})
    assert answers == dict.fromkeys(answers, (404, "not_found"))
