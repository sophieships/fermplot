"""Private read behavior and the limits on initial sizing."""

import pytest

from app.db.seeds.workspaces import COMPANY_HISTORY_ID, COMPANY_SCIENTIST_USER_ID
from app.services.scientific_admission import PREPARATION_CONCURRENT_LIMITS
from tests.planning_fixtures import (
    _counts,
    _design_edit,
    _planner_experiment,
    _planning_role,
    _sizing_request,
)
from tests.planning_fixtures import planning as planning
from tests.test_scientific_queries import _hold_preparation_slots

pytestmark = pytest.mark.integration


@pytest.mark.core
def test_viewer_sizes_one_snapshot_without_changing_the_experiment(
    planning, api_client, principal_factory
):
    client, engine, actor = planning
    experiment = _planner_experiment(client)
    root = f"/api/experiments/{experiment}"
    path = root + "/design-proposals/sizing"
    body = _sizing_request(client, experiment)
    _planning_role(engine, actor, "viewer")
    before = _counts(engine)
    plan = client.get(root + "/analysis-plan").json()
    etag = client.get(root).headers["ETag"]
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    assert response.headers["ETag"] == etag
    assert "no-store" in response.headers["Cache-Control"]
    assert client.post(path, json=body).json() == response.json()
    assert client.get(root + "/design-units").json()["total"] == 0
    assert client.get(root + "/analysis-plan").json() == plan
    assert client.get(root).headers["ETag"] == etag
    assert _counts(engine) == before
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


def test_hidden_factors_split_plots_and_prior_commitments_cannot_be_sized(planning):
    client, _, _ = planning
    experiment = _planner_experiment(client)
    path = f"/api/experiments/{experiment}/design-proposals/sizing"
    body = _sizing_request(client, experiment)
    foreign = _sizing_request(client, _planner_experiment(client))
    assert client.post(path, json=foreign).status_code == 404
    strata = [
        {"factor_id": axis["factor_id"], "stratum": stratum}
        for axis, stratum in zip(body["factors"], ("whole_plot", "sub_plot"), strict=True)
    ]
    plan = {
        "document": {"schema_version": 1, "factor_strata": strata},
        "change_reason": "protocol_update",
    }
    assert _design_edit(client, experiment, "analysis-plan", plan).status_code == 200
    response = client.post(path, json=body)
    assert response.status_code == 422
    assert "split-plot" in response.json()["detail"]["message"]
    unit = {"sample_role": "treatment", "position": 1}
    assert _design_edit(client, experiment, "design-units", {"units": [unit]}).status_code == 200
    response = client.post(path, json=body)
    assert response.status_code == 422
    assert "planned units" in response.json()["detail"]["message"]


def test_sizing_validates_the_body_and_shares_preparation_capacity(planning):
    client, engine, _ = planning
    experiment = _planner_experiment(client)
    path = f"/api/experiments/{experiment}/design-proposals/sizing"
    body = _sizing_request(client, experiment)
    for patch in (
        {"workspace_id": experiment},
        {"block_label": "a"},
        {"response_id": "unknown"},
        {"capacity": True},
        {"noise": []},
    ):
        result = client.post(path, json={**body, **patch})
        assert result.status_code == 422
        assert result.json()["detail"]["code"] == "invalid_design_proposal_request"
    oversized = client.post(path, json={**body, "x": "x" * 17000})
    assert oversized.status_code == 413
    assert "no-store" in oversized.headers["Cache-Control"]
    _hold_preparation_slots(engine, PREPARATION_CONCURRENT_LIMITS["principal"])
    busy = client.post(path, json=body)
    assert busy.status_code == 429
    assert busy.json()["detail"]["code"] == "preparation_concurrency_exceeded"
