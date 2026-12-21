"""A stale or unauthorized comparison cannot publish part of a design."""

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.endpoints import experiment_planner
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.domain import CommandReceipt
from app.models.effects_captures import ExperimentEffectsCapture
from app.services.design_planner import apply
from app.services.effects.retained import captures
from tests.analysis_plan_fixtures import add_other_response
from tests.analysis_plan_fixtures import study as study
from tests.delegated_fixtures import VIEWER_USER_ID
from tests.planning_fixtures import (
    _counts,
    _design_edit,
    _execution_rows,
    _mixed_preview,
    _planner_experiment,
    _planner_preview,
    _planner_request,
    _planning_role,
)
from tests.planning_fixtures import planning as planning
from tests.response_fixtures import _etag, _put_responses, _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plan_equivalence_api import _save, _target
from tests.test_effects_artifact_api import _invalidate

pytestmark = pytest.mark.integration
HISTORY = "/design-proposals/history"


def _assert_stale_review(result):
    assert result.status_code == 409, result.text
    assert result.json()["detail"]["code"] == "inputs_changed"
    assert "Retry-After" not in result.headers


def _no_publication(study, headers):
    assert _etag(study.client, study.experiment_id) == headers["If-Match"]
    assert study.client.get(study.root + HISTORY).json()["total"] == 0
    assert study.client.get(study.root + "/design-units").json()["total"] == 4
    with Session(study.engine) as db:
        assert db.scalar(select(ExperimentEffectsCapture.id)) is None
        assert (
            db.scalar(
                select(CommandReceipt.id).where(
                    CommandReceipt.idempotency_key == headers["Idempotency-Key"]
                )
            )
            is None
        )


@pytest.mark.core
def test_design_rejects_substitutions_and_requires_the_reviewed_revision(planning):
    client, engine, _ = planning
    experiment = _planner_experiment(client)
    request = _planner_request(client, experiment)
    path, headers, body, proposal = _planner_preview(client, experiment, request)
    before = _counts(engine)
    for patch in (
        {"runs": proposal["runs"]},
        {"reason": " "},
        {"key": "unknown"},
        {"workspace_id": str(uuid4())},
    ):
        result = client.post(path, json={**body, **patch}, headers=headers)
        assert result.status_code == 422, result.text
    for patch in (
        {"capacity": 5},
        {"reserve": 0},
        {"seed": 2},
        {"centers": 1},
        {"block_label": "Other"},
        {"model": "two_factor_interactions"},
        {"term": [request["factors"][1]["factor_id"]]},
    ):
        changed = {**body, "request": {**request, **patch}}
        _assert_stale_review(client.post(path, json=changed, headers=headers))
    assert (
        client.post(path, json=body, headers={"If-Match": headers["If-Match"]}).status_code == 422
    )
    assert (
        client.post(path, json=body, headers={"Idempotency-Key": str(uuid4())}).status_code == 428
    )
    assert _counts(engine) == before
    edit = {"factors": [{"id": request["term"][0], "name": "Renamed"}]}
    assert _design_edit(client, experiment, "factors", edit).status_code == 200
    assert client.post(path, json=body, headers=headers).status_code == 412
    assert client.get(f"/api/experiments/{experiment}" + HISTORY).json()["total"] == 0


def test_mixed_adoption_requires_the_reviewed_labels_identity_and_direction(planning):
    client, engine, _ = planning
    experiment, request = _mixed_preview(client)
    path, headers, body, _ = _planner_preview(client, experiment, request)
    category = request["categorical"]
    reversed_pair = {**request, "categorical": {**category, "pair": ["1", "01"]}}
    changed = client.post(path, json={**body, "request": reversed_pair}, headers=headers)
    _assert_stale_review(changed)
    edit = {"factors": [{"id": category["factor_id"], "levels": ["1", "01", "2"]}]}
    assert _design_edit(client, experiment, "factors", edit).status_code == 200
    before = _counts(engine)
    assert client.post(path, json=body, headers=headers).status_code == 412
    headers["If-Match"] = _etag(client, experiment)
    _assert_stale_review(client.post(path, json=body, headers=headers))
    assert _counts(engine) == before
    assert client.get(f"/api/experiments/{experiment}" + HISTORY).json()["total"] == 0

    category["levels"] = edit["factors"][0]["levels"]
    _, headers, body, _ = _planner_preview(client, experiment, request)
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    _, other = _mixed_preview(client)
    foreign = {
        **request,
        "categorical": other["categorical"],
        "term": [request["term"][0], other["categorical"]["factor_id"]],
    }
    hidden = client.post(path, json={**body, "request": foreign}, headers=headers)
    assert hidden.status_code == 404
    assert hidden.json() == {"detail": {"code": "not_found"}}


def test_assumed_scale_is_bound_to_the_initial_review_only(planning):
    client, _, _ = planning
    experiment = _planner_experiment(client)
    root = f"/api/experiments/{experiment}/design-proposals"
    request = _planner_request(client, experiment, analysis_scale="log", capacity=10)
    preview = client.post(root + "/preview", json=request).json()
    assert preview["response_scale"] == "log"
    path, headers, body, _ = _planner_preview(client, experiment, request)
    changed = {**body, "request": {**request, "analysis_scale": "raw"}}
    _assert_stale_review(client.post(path, json=changed, headers=headers))
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    [record] = client.get(root + "/history").json()["designs"]
    assert record["request"]["analysis_scale"] == record["response_scale"] == "log"
    assert record["response_unit_symbol"] is None
    followup = client.post(root + "/preview", json=request)
    assert followup.status_code == 422
    assert "initial design" in followup.json()["detail"]["message"]


@pytest.mark.parametrize("mixed", [False, True])
def test_initial_adoption_retains_the_selected_response_before_results(
    scalar_fixture, api_client, mixed
):
    client = api_client(principal=scalar_fixture.actor)
    if mixed:
        experiment, request = _mixed_preview(client)
    else:
        experiment = _planner_experiment(client)
        request = _planner_request(client, experiment)
    root = f"/api/experiments/{experiment}/design-proposals"
    response = {
        "label": "Mean glucose",
        "position": 1,
        "is_primary": True,
        "analysis_scale": "log",
        "spec": scalar_fixture.spec.model_dump(mode="json"),
    }
    created = _put_responses(client, experiment, {"responses": [response]})
    assert created.status_code == 200, created.text
    identity = _versions(client, experiment)["Mean glucose"]["id"]
    assumed = client.post(root + "/preview", json={**request, "analysis_scale": "log"}).json()
    request["response_id"] = identity
    named = client.post(root + "/preview", json=request).json()
    assert named["response_scale"] == assumed["response_scale"] == "log"
    assert any("target change" in note and "natural-log" in note for note in named["warnings"])
    assert named["digest"] != assumed["digest"]
    assert named["proposals"] == assumed["proposals"]
    assert not any("prior information" in warning for warning in named["warnings"])
    path, headers, body, _ = _planner_preview(client, experiment, request)
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    edit = {"responses": [{"id": identity, "label": "Renamed"}]}
    assert _put_responses(client, experiment, edit).status_code == 200
    [record] = client.get(root + "/history").json()["designs"]
    assert record["request"]["response_id"] == identity
    assert record["response_labels"][identity] == "Mean glucose"
    assert record["response_unit_symbol"] == "g/L"
    assert record["response_scale"] == "log"
    assert not record["prior_captures"]


def test_initial_mixed_design_hides_foreign_and_retired_responses(study):
    client = study.client
    experiment, request = _mixed_preview(client)
    foreign = _versions(client, study.experiment_id)["Peak"]["id"]
    retired = add_other_response(study, experiment, primary=True)
    edit = {"responses": [{"id": retired, "retire": True}]}
    assert _put_responses(client, experiment, edit).status_code == 200
    preview_path = f"/api/experiments/{experiment}/design-proposals/preview"
    path, headers, body, _ = _planner_preview(client, experiment, request)
    for identity in (foreign, retired):
        hidden = {**request, "response_id": identity}
        preview = client.post(preview_path, json=hidden)
        apply_result = client.post(path, json={**body, "request": hidden}, headers=headers)
        for result in (preview, apply_result):
            assert result.status_code == 404
            assert result.json() == {"detail": {"code": "not_found"}}


def test_rank_deficient_diagnostic_is_not_an_adoptable_sheet(planning):
    client, _, _ = planning
    experiment = _planner_experiment(client, ("A",))
    request = _planner_request(client, experiment, model="full_quadratic")
    request["factors"][0]["step"] = "8"
    path, headers, body, _ = _planner_preview(client, experiment, request)
    result = client.post(path, json=body, headers=headers)
    assert result.status_code == 422
    assert result.json()["detail"]["code"] == "invalid_experiment_design"
    assert client.get(f"/api/experiments/{experiment}/design-units").json()["total"] == 0


@pytest.mark.core
def test_adoption_rechecks_the_reviewer_and_scopes_history(
    study, scalar_fixture, api_client, principal_factory
):
    client, experiment = study.client, study.experiment_id
    request = _planner_request(client, experiment, capacity=10)
    path, headers, body, _ = _planner_preview(client, experiment, request)
    viewer = principal_factory(
        "viewer",
        id=VIEWER_USER_ID,
        principal_type="user",
        roles=[],
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
    api_client(principal=viewer, client=client)
    _, _, viewed, _ = _planner_preview(client, experiment, request)
    assert client.post(path, json=body, headers=headers).status_code == 403
    api_client(principal=scalar_fixture.actor, client=client)
    _assert_stale_review(client.post(path, json=viewed, headers=headers))
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    foreign = _planner_request(client, _planner_experiment(client))
    for changed in (foreign, {**request, "response_id": str(uuid4())}):
        result = client.post(path, json={**body, "request": changed}, headers=headers)
        assert result.status_code == 404
        assert result.json() == {"detail": {"code": "not_found"}}
    api_client(principal=viewer, client=client)
    assert client.get(study.root + HISTORY).json()["total"] == 1
    outsider = api_client(
        principal=principal_factory(
            "scientist",
            id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            roles=["scientist"],
            workspace_id=COMPANY_HISTORY_ID,
        )
    )
    for result in (
        outsider.get(study.root + HISTORY),
        outsider.post(path, json=body, headers=headers),
    ):
        assert result.status_code == 404
        assert result.json() == {"detail": {"code": "not_found"}}


@pytest.mark.core
@pytest.mark.parametrize("change", ["capacity", "permission"])
def test_budget_and_live_role_checked_after_preparation_even_without_results(
    planning, monkeypatch, change
):
    client, engine, actor = planning
    experiment = _planner_experiment(client)
    path, headers, body, _ = _planner_preview(
        client, experiment, _planner_request(client, experiment)
    )
    prepare = experiment_planner.prepare_adoption

    def intervene(*args, **kwargs):
        result = prepare(*args, **kwargs)
        if change == "capacity":
            _execution_rows(engine, experiment_id=experiment)
        else:
            _planning_role(engine, actor.model_copy(deep=True), "viewer")
        return result

    monkeypatch.setattr(experiment_planner, "prepare_adoption", intervene)
    refused = client.post(path, json=body, headers=headers)
    if change == "capacity":
        _assert_stale_review(refused)
    else:
        assert refused.status_code == 403, refused.text
    assert _etag(client, experiment) == headers["If-Match"]
    assert client.get(f"/api/experiments/{experiment}/design-units").json()["total"] == 0


@pytest.mark.core
@pytest.mark.parametrize("published", [True, False])
def test_run_drift_between_preparation_and_lock_requires_new_review(study, monkeypatch, published):
    client, experiment = study.client, study.experiment_id
    request = _planner_request(client, experiment, capacity=10)
    if published:
        study.refresh(study.run_ids)
        request["response_id"] = study.effects()["response_id"]
    path, headers, body, _ = _planner_preview(client, experiment, request)
    prepare = experiment_planner.prepare_adoption

    def change_run(*args, **kwargs):
        result = prepare(*args, **kwargs)
        _invalidate(study, study.run_ids[0])
        return result

    with monkeypatch.context() as patch:
        patch.setattr(experiment_planner, "prepare_adoption", change_run)
        _assert_stale_review(client.post(path, json=body, headers=headers))
    _no_publication(study, headers)
    _assert_stale_review(client.post(path, json=body, headers=headers))
    if published:
        study.refresh(study.run_ids[:1])
        _assert_stale_review(client.post(path, json=body, headers=headers))
    _no_publication(study, headers)
    _, _, refreshed, _ = _planner_preview(client, experiment, request)
    assert client.post(path, json=refreshed, headers=headers).status_code == 200


@pytest.mark.core
@pytest.mark.parametrize("published", [True, False])
def test_catalog_change_at_the_fence_requires_new_review(study, monkeypatch, published):
    client, experiment = study.client, study.experiment_id
    if published:
        study.refresh(study.run_ids)
    request = _planner_request(client, experiment, capacity=10)
    path, headers, body, _ = _planner_preview(client, experiment, request)
    target = captures if published else apply
    fence = target.fence_catalog_epoch

    def change_catalog(db, expected):
        with study.engine.begin() as writer:
            writer.exec_driver_sql("UPDATE units SET id=id WHERE false")
        fence(db, expected)

    with monkeypatch.context() as patch:
        patch.setattr(target, "fence_catalog_epoch", change_catalog)
        _assert_stale_review(client.post(path, json=body, headers=headers))
    _assert_stale_review(client.post(path, json=body, headers=headers))
    _no_publication(study, headers)
    _, _, refreshed, _ = _planner_preview(client, experiment, request)
    assert client.post(path, json=refreshed, headers=headers).status_code == 200


@pytest.mark.core
def test_failed_validation_of_combined_levels_rolls_back_units_assignments_and_capture(study):
    client, experiment = study.client, study.experiment_id
    assert _save(study, _target(study)).status_code == 200
    study.refresh(study.run_ids)
    request = _planner_request(client, experiment, capacity=10)
    request["factors"][0].update(low="0", high="12")
    path, headers, body, _ = _planner_preview(client, experiment, request)
    reads = ("/conditions", "/design-units", "/analysis-plan", "/activity")
    before = [client.get(study.root + suffix).json() for suffix in reads]
    result = client.post(path, json=body, headers=headers)
    assert result.status_code == 422, result.text
    assert result.json()["detail"]["code"] == "analysis_plan_equivalence_target_invalid"
    _no_publication(study, headers)
    assert [client.get(study.root + suffix).json() for suffix in reads] == before
