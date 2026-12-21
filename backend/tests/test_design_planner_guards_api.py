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
    _planner_experiment,
    _planner_request,
    _planning_role,
)
from tests.planning_fixtures import planning as planning
from tests.test_scientific_queries import _hold_preparation_slots

pytestmark = pytest.mark.integration


@pytest.mark.core
def test_viewer_preview_is_private_and_does_not_change_the_experiment(
    planning, api_client, principal_factory
):
    client, engine, actor = planning
    experiment = _planner_experiment(client)
    root = f"/api/experiments/{experiment}"
    path = root + "/design-proposals/preview"
    body = _planner_request(client, experiment)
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
def test_unbound_runs_or_incomplete_units_cannot_supply_a_followup(planning, existing):
    client, engine, _ = planning
    experiment = _planner_experiment(client)
    body = _planner_request(client, experiment, capacity=50)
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
    plan = {"document": {"schema_version": 1, "factor_strata": strata}}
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
