"""Guard design previews against hidden inputs and unsupported prior commitments."""

from uuid import uuid4

import pytest

from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
)
from app.services.scientific_admission import PREPARATION_CONCURRENT_LIMITS
from tests.planning_fixtures import (
    _counts,
    _design_edit,
    _execution_rows,
    _mixed_preview,
    _planner_experiment,
    _planner_request,
    _planning_role,
    _sizing_request,
)
from tests.planning_fixtures import planning as planning
from tests.test_scientific_queries import _hold_preparation_slots

pytestmark = pytest.mark.integration


@pytest.mark.core
@pytest.mark.parametrize("mixed", [False, True])
def test_viewer_preview_is_private_and_does_not_change_the_experiment(
    planning, api_client, principal_factory, mixed
):
    client, engine, actor = planning
    if mixed:
        experiment, body = _mixed_preview(client)
    else:
        experiment = _planner_experiment(client)
        body = _planner_request(client, experiment)
    root = f"/api/experiments/{experiment}"
    path = root + "/design-proposals/preview"
    before = _counts(engine)
    plan = client.get(root + "/analysis-plan").json()
    etag = client.get(root).headers["ETag"]
    _planning_role(engine, actor, "viewer")
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["ETag"] == etag
    assert response.json()["remaining_capacity"] == 0
    assert client.post(path, json=body).json() == response.json()
    assert client.get(root + "/design-units").json()["total"] == 0
    assert client.get(root + "/analysis-plan").json() == plan
    other = api_client(
        principal=principal_factory(
            "scientist",
            id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            roles=["scientist"],
            workspace_id=COMPANY_HISTORY_ID,
        )
    )
    hidden = other.post(path, json=body)
    assert hidden.status_code == 404
    assert hidden.json() == {"detail": {"code": "not_found"}}
    assert _counts(engine) == before


def test_preview_requires_exactly_the_active_numeric_factor_identities(planning):
    client, _, _ = planning
    experiment = _planner_experiment(client)
    path = f"/api/experiments/{experiment}/design-proposals/preview"
    body = _planner_request(client, experiment)
    foreign = _planner_request(client, _planner_experiment(client))
    hidden = client.post(path, json=foreign)
    assert hidden.status_code == 404
    assert hidden.json() == {"detail": {"code": "not_found"}}
    subset = {**body, "factors": body["factors"][:1]}
    assert client.post(path, json=subset).status_code == 422
    retired = {"id": body["factors"][1]["factor_id"], "retire": True}
    assert _design_edit(client, experiment, "factors", {"factors": [retired]}).status_code == 200
    assert client.post(path, json=body).status_code == 404
    assert client.post(path, json=subset).status_code == 200
    category = {"name": "C", "kind": "categorical", "levels": ["a", "b"], "position": 3}
    assert _design_edit(client, experiment, "factors", {"factors": [category]}).status_code == 200
    mixed = _planner_request(client, experiment)
    denied = client.post(path, json=mixed)
    assert denied.status_code == 422
    assert "numeric" in denied.json()["detail"]["message"]


@pytest.mark.parametrize("existing", ["planned_unit", "unbound_run", "archived_run"])
@pytest.mark.parametrize("mixed", [False, True])
def test_unbound_runs_or_incomplete_units_cannot_supply_a_followup(planning, existing, mixed):
    client, engine, _ = planning
    if mixed:
        experiment, body = _mixed_preview(client)
    else:
        experiment = _planner_experiment(client)
        body = _planner_request(client, experiment)
    body["capacity"] = 50
    if existing == "planned_unit":
        unit = {"sample_role": "treatment", "position": 1}
        result = _design_edit(client, experiment, "design-units", {"units": [unit]})
        assert result.status_code == 200, result.text
    else:
        state = "archived" if existing == "archived_run" else "completed"
        _execution_rows(engine, statuses=(state,), experiment_id=experiment)
    result = client.post(f"/api/experiments/{experiment}/design-proposals/preview", json=body)
    assert result.status_code == 422
    assert result.json()["detail"]["code"] == "invalid_experiment_design"
    if mixed:
        assert "Follow-ups require numeric factors only" in result.json()["detail"]["message"]
        assert "planned units or home runs" in result.json()["detail"]["message"]


def test_reserve_and_center_restrictions_apply_before_search(planning):
    client, _, _ = planning
    experiment = _planner_experiment(client)
    path = f"/api/experiments/{experiment}/design-proposals/preview"
    body = _planner_request(client, experiment)
    body["factors"][0].update(low="1", high="4", step="1")
    for patch, word in [
        ({"capacity": 5}, "reserve"),
        ({"centers": 1}, "center"),
        ({"centers": 3}, "non-center"),
    ]:
        response = client.post(path, json={**body, **patch})
        assert response.status_code == 422
        assert word in response.json()["detail"]["message"]
    for patch in (
        {"workspace_id": str(uuid4())},
        {"run_ids": [str(uuid4())]},
        {"response_ids": [str(uuid4())]},
        {"count": True},
        {"seed": 1.2},
        {"block_label": " "},
        {"max_iterations": 30},
    ):
        response = client.post(path, json={**body, **patch})
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "invalid_design_proposal_request"
    oversized = client.post(path, json={**body, "extra": "x" * 17000})
    assert oversized.status_code == 413
    assert "no-store" in oversized.headers["Cache-Control"]


def test_split_plot_declaration_excludes_an_independent_design(planning):
    client, _, _ = planning
    experiment = _planner_experiment(client)
    body = _planner_request(client, experiment)
    strata = [
        {"factor_id": axis["factor_id"], "stratum": stratum}
        for axis, stratum in zip(body["factors"], ("whole_plot", "sub_plot"), strict=True)
    ]
    plan = {
        "document": {"schema_version": 1, "factor_strata": strata},
        "change_reason": "protocol_update",
    }
    result = _design_edit(client, experiment, "analysis-plan", plan)
    assert result.status_code == 200, result.text
    response = client.post(f"/api/experiments/{experiment}/design-proposals/preview", json=body)
    assert response.status_code == 422
    assert "split-plot" in response.json()["detail"]["message"]


def test_initial_search_shares_the_interactive_preparation_limit(planning):
    client, engine, _ = planning
    experiment = _planner_experiment(client)
    path = f"/api/experiments/{experiment}/design-proposals/preview"
    body = _planner_request(client, experiment)
    assert client.post(path, json=body).status_code == 200
    _hold_preparation_slots(engine, PREPARATION_CONCURRENT_LIMITS["principal"])
    response = client.post(path, json=body)
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "preparation_concurrency_exceeded"


def test_mixed_preview_distinguishes_numeric_coding_and_effects_tests(planning):
    client, _, _ = planning
    experiment, body = _mixed_preview(client)
    path = f"/api/experiments/{experiment}/design-proposals/preview"
    x = body["factors"][0]["factor_id"]
    label = body["categorical"]["factor_id"]
    codings = [{"factor_id": uid, "coding": "categories"} for uid in (x, label)]
    plan = {
        "document": {"schema_version": 1, "factor_codings": codings},
        "change_reason": "protocol_update",
    }
    saved = _design_edit(client, experiment, "analysis-plan", plan)
    assert saved.status_code == 200, saved.text
    slopes = client.post(path, json=body)
    assert slopes.status_code == 200, slopes.text
    warnings = slopes.json()["warnings"]
    assert any(w.endswith("categories for X.") for w in warnings)
    assert any("pair of slopes" in w for w in warnings)
    assert any("rank loss" in w for w in warnings)
    labels = client.post(path, json={**body, "term": [label]})
    assert labels.status_code == 200, labels.text
    assert any("multiple label comparisons" in w for w in labels.json()["warnings"])


def test_category_requires_the_latest_visible_labels_and_identity(planning):
    client, _, _ = planning
    experiment, body = _mixed_preview(client)
    path = f"/api/experiments/{experiment}/design-proposals/preview"
    category = body["categorical"]
    first = client.post(path, json=body)
    assert first.status_code == 200, first.text
    _, other = _mixed_preview(client)
    foreign = client.post(
        path,
        json={
            **body,
            "categorical": other["categorical"],
            "term": body["term"][:1] + other["term"][1:],
        },
    )
    assert foreign.status_code == 404
    assert foreign.json() == {"detail": {"code": "not_found"}}
    for labels in (["01", "1"], ["01", "1", "11"], ["01", "1", "10", "11"]):
        response = client.post(path, json={**body, "categorical": {**category, "levels": labels}})
        assert response.status_code == 422
        assert "current" in response.json()["detail"]["message"]
    identity = category["factor_id"]
    change = {"id": identity, "levels": ["1", "01", "2"]}
    assert _design_edit(client, experiment, "factors", {"factors": [change]}).status_code == 200
    assert client.post(path, json=body).status_code == 422
    category["levels"] = change["levels"]
    current = client.post(path, json=body)
    assert current.status_code == 200, current.text
    assert current.headers["ETag"] != first.headers["ETag"]
    assert current.json()["digest"] != first.json()["digest"]
    retire = {"id": identity, "retire": True}
    assert _design_edit(client, experiment, "factors", {"factors": [retire]}).status_code == 200
    assert client.post(path, json=body).status_code == 404


def test_sizing_refuses_an_experiment_with_a_categorical_factor(planning):
    client, _, _ = planning
    experiment, _ = _mixed_preview(client)
    path = f"/api/experiments/{experiment}/design-proposals/sizing"
    response = client.post(path, json=_sizing_request(client, experiment))
    assert response.status_code == 422
    assert "only numeric" in response.json()["detail"]["message"]
