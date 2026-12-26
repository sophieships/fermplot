"""Only the reviewed qualifying allocation can become the active design."""

from collections import Counter
from uuid import uuid4

import pytest

from app.api.endpoints import experiment_planner
from app.services.design_planner import sizing
from tests.planning_fixtures import (
    _counts,
    _design_edit,
    _execution_rows,
    _planner_experiment,
    _planning_role,
    _sizing_preview,
    _sizing_request,
)
from tests.planning_fixtures import planning as planning
from tests.response_fixtures import _put_responses, _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import _read
from tests.test_design_planner_adoption_guards_api import _assert_stale_review

pytestmark = pytest.mark.integration


@pytest.mark.core
@pytest.mark.reference
@pytest.mark.parametrize("policy", ["intact", "any_one_loss"])
def test_adopt_first_qualifying_quadratic_allocation_in_execution_order(planning, policy):
    client, engine, _ = planning
    experiment = _planner_experiment(client, ("A", "B", "C"))
    root = f"/api/experiments/{experiment}"
    request = _sizing_request(
        client,
        experiment,
        model="full_quadratic",
        noise=[1],
        goal={"kind": "detection", "change": 1.5},
        seed=17,
        placement="spaced",
        capacity=29,
        reserve=1,
    )
    request["term"] *= 2
    for axis in request["factors"]:
        axis.update(low="-1", high="1")
    prior = _read(client, experiment)["current"]
    path, headers, body, read = _sizing_preview(client, experiment, request, policy)
    sheet = read[policy]["first_found"]
    runs = sheet["runs"]
    if policy == "intact":
        assert sheet["layout"]["family"] == "box_behnken"
        assert len(runs) == 19
        assert sum(row["center"] for row in runs) == 7
        assert sheet["metrics"][0]["probability"] == pytest.approx(0.8061591859)
    else:
        assert sheet["layout"]["family"] == "face_centered_ccd"
        assert len(runs) == 28
        assert not any(row["center"] for row in runs)
        repeats = Counter(tuple(sorted(row["settings"].items())) for row in runs)
        assert len(repeats) == 14 and set(repeats.values()) == {2}
        assert sheet["metrics"][0]["probability"] == pytest.approx(0.8822217763)
        assert sheet["metrics"][0]["worst_loss_probability"] == pytest.approx(0.8453093368)
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    counts = _counts(engine)
    replay = client.post(path, json=body, headers=headers)
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json() == saved.json()
    swapped = "intact" if policy == "any_one_loss" else "any_one_loss"
    mismatch = client.post(path, json={**body, "policy": swapped}, headers=headers)
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "idempotency_key_mismatch"
    assert _counts(engine) == counts

    units = client.get(root + "/design-units").json()["units"]
    cells = client.get(root + "/conditions", params={"limit": 100}).json()["assignments"]
    for unit, row in zip(units, runs, strict=True):
        assert unit["design_role"] == ("center_point" if row["center"] else "factorial")
        assert unit["replicate_kind"] == "independent"
        assert {
            cell["factor_id"]: cell["value_numeric"]
            for cell in cells
            if cell["unit_id"] == unit["id"]
        } == row["settings"]
    current, previous = _read(client, experiment)["revisions"]
    assert previous == prior
    assert current["document"]["effects_model"] == "full_quadratic"
    assert {c["factor_id"]: c["coding"] for c in current["document"]["factor_codings"]} == {
        axis["factor_id"]: "number" for axis in request["factors"]
    }
    [record] = client.get(root + "/design-proposals/history").json()["designs"]
    assert record["revision_id"] == current["id"]
    assert record["added_unit_ids"] == [unit["id"] for unit in units]
    assert record["preview_digest"] == body["digest"]
    assert record["policy"] == policy
    assert record["algorithm_version"] == read["algorithm_version"]
    assert record["proposal"] == sheet
    assert record["request"] == read["inputs"]
    assert record["contrast"] == "endpoint_average_minus_midpoint"
    assert record["warnings"] == read["warnings"]
    assert any("numeric coding" in warning for warning in record["warnings"])


@pytest.mark.parametrize(
    ("goal", "target", "count", "worst"),
    [
        ({"kind": "precision", "half_width": 1}, 0.9, 36, 0.9037017458),
        ({"kind": "equivalence", "margin": 1, "true_difference": 0}, 0.8, 57, 0.8082393469),
    ],
)
def test_adopt_full_contrast_goal_with_multiple_noise_scenarios(
    planning, goal, target, count, worst
):
    client, _, _ = planning
    experiment = _planner_experiment(client)
    request = _sizing_request(
        client, experiment, goal=goal, target=target, capacity=65, analysis_scale="log"
    )
    path, headers, body, read = _sizing_preview(client, experiment, request)
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    [record] = client.get(path.replace("/apply", "/history")).json()["designs"]
    assert record["request"]["goal"] == goal
    assert record["request"]["analysis_scale"] == "log"
    assert record["request"]["target"] == target
    assert record["scenarios"] == [
        {"source": "declared", "sd": 1},
        {"source": "declared", "sd": 1.25},
    ]
    assert record["proposal"] == read["any_one_loss"]["first_found"]
    assert len(record["added_unit_ids"]) == count
    assert record["proposal"]["metrics"][1]["worst_loss_probability"] == pytest.approx(worst)


def test_named_log_response_and_transferable_pilot_are_frozen(scalar_fixture, api_client):
    client = api_client(principal=scalar_fixture.actor)
    experiment = _planner_experiment(client)
    response = {
        "label": "Mean glucose",
        "position": 1,
        "is_primary": True,
        "analysis_scale": "log",
        "spec": scalar_fixture.spec.model_dump(mode="json"),
    }
    assert _put_responses(client, experiment, {"responses": [response]}).status_code == 200
    identity = _versions(client, experiment)["Mean glucose"]["id"]
    pilot = {
        "assumption": "independent_transferable_gaussian",
        "sd": 0.9,
        "df": 6,
        "confidence": 0.8,
    }
    request = _sizing_request(client, experiment, response_id=identity, noise=[], pilot=pilot)
    root = f"/api/experiments/{experiment}/design-proposals"
    wrong = client.post(root + "/sizing", json=request)
    assert wrong.status_code == 422
    assert wrong.json()["detail"]["code"] == "invalid_experiment_design"
    request["analysis_scale"] = "log"
    path, headers, body, read = _sizing_preview(client, experiment, request)
    assert read["response_label"] == "Mean glucose"
    assert read["response_unit_symbol"] == "g/L"
    unnamed = {**request, "response_id": None}
    _assert_stale_review(client.post(path, json={**body, "request": unnamed}, headers=headers))
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    edit = {"responses": [{"id": identity, "label": "Renamed"}]}
    assert _put_responses(client, experiment, edit).status_code == 200
    [record] = client.get(root + "/history").json()["designs"]
    assert record["response_labels"][identity] == "Mean glucose"
    assert record["response_unit_symbol"] == "g/L"
    assert record["request"]["response_id"] == identity
    assert record["request"]["analysis_scale"] == "log"
    assert record["request"]["pilot"] == pilot
    assert record["request"]["noise"] == []
    assert [row["source"] for row in record["scenarios"]] == ["pilot", "pilot_upper"]
    assert record["scenarios"][1]["sd"] == pytest.approx(1.258179758184)
    assert client.post(path, json=body, headers=headers).json() == saved.json()


@pytest.mark.core
def test_same_sheet_needs_the_review_for_the_selected_policy(planning):
    client, engine, actor = planning
    experiment = _planner_experiment(client, ("A", "B", "C", "D"))
    request = _sizing_request(client, experiment, model="main_effects", target=0.1, noise=[1])
    path, headers, body, read = _sizing_preview(client, experiment, request)
    assert read["intact"]["first_found"] == read["any_one_loss"]["first_found"]
    assert read["intact"]["digest"] != read["any_one_loss"]["digest"]
    before = _counts(engine)
    for patch in (
        {"policy": "intact"},
        {"digest": "a" * 64},
        {"request": {**request, "seed": 2}},
        {"request": {**request, "target": 0.11}},
    ):
        _assert_stale_review(client.post(path, json={**body, **patch}, headers=headers))
    for patch in ({"key": "full_factorial"}, {"policy": "other"}, {"runs": []}, {"reason": ""}):
        assert client.post(path, json={**body, **patch}, headers=headers).status_code == 422
    hidden = {**request, "response_id": str(uuid4())}
    assert client.post(path, json={**body, "request": hidden}, headers=headers).status_code == 404
    assert (
        client.post(path, json=body, headers={"Idempotency-Key": str(uuid4())}).status_code == 428
    )
    assert _counts(engine) == before
    edit = {"factors": [{"id": request["term"][0], "name": "Renamed"}]}
    assert _design_edit(client, experiment, "factors", edit).status_code == 200
    assert client.post(path, json=body, headers=headers).status_code == 412
    _planning_role(engine, actor, "viewer")
    assert client.post(path, json=body, headers=headers).status_code == 403


def test_unresolved_or_missing_sheet_cannot_be_adopted(planning):
    client, engine, _ = planning
    experiment = _planner_experiment(client)
    request = _sizing_request(client, experiment, capacity=14, noise=[1], target=0.8572901105)
    path, headers, body, read = _sizing_preview(client, experiment, request, "intact")
    assert read["intact"]["ranges"][-1]["status"] == "unresolved"
    before = _counts(engine)
    for policy in ("intact", "any_one_loss"):
        assert read[policy]["first_found"] is None
        assert read[policy]["digest"] is None
        forged = {**body, "policy": policy, "digest": "0" * 64}
        _assert_stale_review(client.post(path, json=forged, headers=headers))
    assert _counts(engine) == before


@pytest.mark.parametrize("change", ["occupied", "catalog"])
def test_qualification_rechecked_against_locked_snapshot(planning, monkeypatch, change):
    client, engine, _ = planning
    experiment = _planner_experiment(client)
    request = _sizing_request(client, experiment)
    path, headers, body, _ = _sizing_preview(client, experiment, request)
    lost = {**request, "capacity": 18}
    _assert_stale_review(client.post(path, json={**body, "request": lost}, headers=headers))
    prepare = experiment_planner.prepare_adoption

    def intervene(*args, **kwargs):
        prepared = prepare(*args, **kwargs)
        if change == "occupied":
            _execution_rows(engine, experiment_id=experiment)
        else:
            with engine.begin() as writer:
                writer.exec_driver_sql("UPDATE units SET id=id WHERE false")
        return prepared

    monkeypatch.setattr(experiment_planner, "prepare_adoption", intervene)
    _assert_stale_review(client.post(path, json=body, headers=headers))
    assert client.get(path.replace("/apply", "/history")).json()["total"] == 0
    assert client.get(f"/api/experiments/{experiment}/design-units").json()["total"] == 0
    if change == "catalog":
        _, refreshed, updated, _ = _sizing_preview(client, experiment, request)
        assert refreshed["If-Match"] == headers["If-Match"]
        assert updated["digest"] != body["digest"]


def test_regeneration_rejects_a_changed_score_even_when_the_sheet_still_qualifies(
    planning, monkeypatch
):
    client, engine, _ = planning
    experiment = _planner_experiment(client)
    request = _sizing_request(client, experiment)
    path, headers, body, read = _sizing_preview(client, experiment, request)
    before = _counts(engine)
    probabilities = sizing.probabilities

    def shifted(*args):
        return [None if value is None else value - 0.0001 for value in probabilities(*args)]

    monkeypatch.setattr(sizing, "probabilities", shifted)
    _, _, _, updated = _sizing_preview(client, experiment, request)
    assert (
        updated["any_one_loss"]["first_found"]["runs"]
        == read["any_one_loss"]["first_found"]["runs"]
    )
    _assert_stale_review(client.post(path, json=body, headers=headers))
    assert _counts(engine) == before
