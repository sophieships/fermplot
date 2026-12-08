"""Comparison adjustments and refusals over HTTP."""

import math
from collections import Counter

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementNormalized
from tests.analysis_plan_fixtures import add_other_response, refresh_effects_values
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact, _detail
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("study", [("wide-categorical", "maximize")], indirect=True)
def test_forty_categorical_levels_are_compared_with_the_best(study):
    refresh_effects_values(study, [3.0 + i // 2 / 40 + i % 2 / 8 for i in range(80)])

    read = study.client.get(study.root + "/effects")

    assert read.status_code == 200, read.text
    (response,) = read.json()["responses"]
    assert response["outcome"] == "fitted"
    assert Counter(point["levels"][0] for point in response["fit"]["design_points"]) == {
        f"Level {i:02}": 2 for i in range(40)
    }
    assert response["fit"]["best_levels"] == {"Dose": "Level 39"}
    assert len(response["fit"]["effects"]) == 40
    assert all(row["adjustment"] == "hsu" for row in response["fit"]["effects"])


@pytest.mark.parametrize("study", [("blocked-categorical", "maximize")], indirect=True)
def test_unbalanced_blocked_comparisons_fit_after_losing_one_unit(study):
    refresh_effects_values(study, [3.0 + math.sin(i) / 2 for i in range(len(study.run_ids))])

    response = study.effects()
    fit = response["fit"]

    assert response["exclusions"] == {"unexecuted": 1}
    assert fit["left_out"] == []
    blocks = {point["unit_id"]: point["block"] for point in fit["design_points"]}
    assert Counter(blocks.values()) == {"B1": 24, "B2": 24}
    assert Counter(blocks[unit["unit_id"]] for unit in fit["units"]) == {"B1": 23, "B2": 24}
    assert {row["level"] for row in fit["effects"] if row["adjustment"] == "hsu"} == {
        f"Level {i:02}" for i in range(12)
    }


def _choose_quadratic(study):
    (dose,) = study.client.get(study.root + "/factors").json()["factors"]
    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                "schema_version": 1,
                "effects_model": "full_quadratic",
                "factor_codings": [{"factor_id": dose["id"], "coding": "number"}],
            }
        },
    )


@pytest.mark.parametrize("study", [("numeric-nine", "maximize")], indirect=True)
def test_nine_quadratic_levels_are_compared_with_the_best(study):
    _choose_quadratic(study)
    refresh_effects_values(study, [3.0 + math.sin(i) / 2 for i in range(len(study.run_ids))])

    fit = study.effects()["fit"]

    assert {row["level"] for row in fit["effects"] if row["adjustment"] == "hsu"} == {
        "0",
        "1",
        "4",
        "9",
        "16",
        "25",
        "36",
        "49",
        "64",
    }


@pytest.mark.parametrize("study", [("numeric-budget", "maximize")], indirect=True)
def test_over_budget_response_leaves_room_for_the_next_response(study):
    _choose_quadratic(study)
    add_other_response(study, study.experiment_id, primary=False)
    refresh_effects_values(study, [3.0 + math.sin(i) / 2 for i in range(len(study.run_ids))])
    study.refresh(study.run_ids, "Other response")

    read = study.client.get(study.root + "/effects")

    assert read.status_code == 200, read.text
    peak, other = read.json()["responses"]
    assert (peak["label"], peak["outcome"]) == ("Peak", "refused")
    assert (other["label"], other["outcome"]) == ("Other response", "fitted")
    assert peak["refusal"]["reason"] == "comparison_family_too_large"
    assert peak["refusal"]["factors"] == ["Dose"]


@pytest.fixture
def near_budget_responses(study):
    _choose_quadratic(study)
    spec = _versions(study.client, study.experiment_id)["Peak"]["active_spec"]["spec"]
    run_id = study.run_ids[0]
    with Session(study.engine) as db:
        reading = db.scalars(
            select(Measurement).where(Measurement.run_id == run_id, Measurement.time_hours == 1)
        ).one()
        reading.quality = "bad"
        db.get_one(MeasurementNormalized, reading.normalized_measurement_id).quality = "bad"
        rewrite_run_channels(db, run_id)
        db.commit()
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


def _read_responses(study, response_ids=None):
    params = {"response_ids": response_ids} if response_ids else {}
    read = study.client.get(study.root + "/effects", params=params)
    assert read.status_code == 200, read.text
    return read.json()["responses"]


@pytest.mark.parametrize("study", [("numeric-near-budget", "maximize")], indirect=True)
@pytest.mark.usefixtures("near_budget_responses")
def test_near_budget_responses_fit_in_joint_and_filtered_reads(study):
    definitions = _versions(study.client, study.experiment_id)
    (peak,), (other,) = [
        _read_responses(study, [definitions[label]["id"]]) for label in ("Peak", "Other response")
    ]
    for response in (peak, other):
        assert response["outcome"] == "fitted", response["refusal"]
        assert [effect["adjustment"] for effect in response["fit"]["effects"]] == ["hsu"] * 57
    assert peak["fit"]["residual_df"] == other["fit"]["residual_df"] + 1

    together = _read_responses(study)

    assert [response["outcome"] for response in together] == ["fitted", "fitted"]
    assert together == [peak, other]


@pytest.mark.parametrize("study", [("numeric-near-budget", "maximize")], indirect=True)
@pytest.mark.usefixtures("near_budget_responses", "enable_effects_artifacts")
def test_near_budget_capture_agrees_with_the_live_read(study):
    _, other = _read_responses(study)
    spec = {
        "kind": "effects:v1",
        "title": "Other response effects",
        "experiment_id": str(study.experiment_id),
        "response_id": other["response_id"],
    }
    artifact_id = _created_artifact(study, spec)
    payload = _detail(study, artifact_id)["head_materialization"]["payload"]
    kept = study.client.get(study.root + f"/effects/captures/{payload['capture_id']}")

    assert kept.status_code == 200, kept.text
    captured = kept.json()["response"]
    assert captured["outcome"] == "fitted", captured["refusal"]
    assert captured["outcome"] == other["outcome"], other["refusal"]
    assert captured == payload["response"] == other
