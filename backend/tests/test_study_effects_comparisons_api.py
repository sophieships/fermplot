"""Comparison refusals and the agreement of filtered, joint and captured reads over HTTP."""

import math

import pytest
from sqlalchemy.orm import Session

from tests.analysis_plan_fixtures import (
    add_other_response,
    refresh_effects_values,
    set_retained_quality,
)
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact, _detail
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


def _read_responses(study, response_ids=None):
    params = {"response_ids": response_ids} if response_ids else {}
    read = study.client.get(study.root + "/effects", params=params)
    assert read.status_code == 200, read.text
    return read.json()["responses"]


@pytest.mark.parametrize("study", [("comparison-budget", "maximize")], indirect=True)
def test_over_budget_response_leaves_room_for_the_next_response(study):
    add_other_response(study, study.experiment_id, primary=False)
    refresh_effects_values(study, [3.0 + math.sin(i) / 2 for i in range(len(study.run_ids))])
    study.refresh(study.run_ids, "Other response")

    peak, other = _read_responses(study)

    assert (peak["label"], peak["outcome"]) == ("Peak", "refused")
    assert (other["label"], other["outcome"]) == ("Other response", "fitted")
    assert peak["refusal"]["reason"] == "comparison_family_too_large"
    assert peak["refusal"]["factors"] == ["Feed"]


@pytest.mark.parametrize("study", [("replicated-quadratic", "maximize")], indirect=True)
@pytest.mark.usefixtures("enable_effects_artifacts")
def test_compared_responses_agree_in_filtered_joint_and_captured_reads(study):
    document = {"schema_version": 1, "effects_model": "full_quadratic"}
    study.write("PUT", "/analysis-plan", {"document": document})
    spec = _versions(study.client, study.experiment_id)["Peak"]["active_spec"]["spec"]
    with Session(study.engine) as db, db.begin():
        set_retained_quality(db, study.run_ids[0], "bad", hours=1)
    spec["selection"]["window"] = {"kind": "interval", "start_hours": 1, "end_hours": 1}
    study.write(
        "PUT",
        "/responses",
        {
            "responses": [
                {"label": "Other response", "position": 2, "objective": "maximize", "spec": spec}
            ]
        },
    )
    refresh_effects_values(study, [3.0 + math.sin(i) / 2 for i in range(len(study.run_ids))])
    study.refresh(study.run_ids, "Other response")

    definitions = _versions(study.client, study.experiment_id)
    (peak,), (other,) = [
        _read_responses(study, [definitions[label]["id"]]) for label in ("Peak", "Other response")
    ]
    for response in (peak, other):
        assert response["outcome"] == "fitted", response["refusal"]
        assert [effect["adjustment"] for effect in response["fit"]["effects"]] == ["hsu"] * 3
    # Only the second response loses the bad reading.
    assert (peak["fit"]["residual_df"], other["fit"]["residual_df"]) == (3, 2)
    assert _read_responses(study) == [peak, other]

    spec = {
        "kind": "effects:v1",
        "title": "Other response effects",
        "experiment_id": str(study.experiment_id),
        "response_id": other["response_id"],
    }
    payload = _detail(study, _created_artifact(study, spec))["head_materialization"]["payload"]
    kept = study.client.get(study.root + f"/effects/captures/{payload['capture_id']}")
    assert kept.status_code == 200, kept.text
    assert kept.json()["response"] == payload["response"] == other
