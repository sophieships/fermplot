"""Initial design comparison against the golden API contract."""

import pytest

from tests.contract_conformance._harness import authorized_headers, check_case, registered, schema
from tests.planning_fixtures import _mixed_preview, _planner_experiment, _planner_request
from tests.planning_fixtures import planning as planning

pytestmark = pytest.mark.integration
PATH = "/api/experiments/{experiment_id}/design-proposals/preview"


@pytest.mark.parametrize("operation", [registered(schema[PATH]["post"])])
def test_initial_design_comparison(operation, planning):
    client, _, actor = planning
    experiment = _planner_experiment(client)
    case = operation.Case(
        path_parameters={"experiment_id": experiment},
        body=_planner_request(client, experiment),
        media_type="application/json",
        headers=authorized_headers(actor),
    )
    result = check_case(case, client)
    assert result.status_code == 200, result.text
    factorial = result.json()["proposals"][0]
    assert factorial["key"] == "full_factorial"
    assert factorial["metrics"]["standard_error"] == pytest.approx(0.5)
    assert factorial["efficiency"]["d_efficiency_lower_bound"] == 1


@pytest.mark.parametrize("operation", [registered(schema[PATH]["post"])])
def test_mixed_design_comparison(operation, planning):
    client, _, actor = planning
    experiment, body = _mixed_preview(client)
    case = operation.Case(
        path_parameters={"experiment_id": experiment},
        body=body,
        media_type="application/json",
        headers=authorized_headers(actor),
    )
    result = check_case(case, client)
    assert result.status_code == 200, result.text
    [sheet] = result.json()["proposals"]
    identity = body["categorical"]["factor_id"]
    assert {run["settings"][identity] for run in sheet["runs"]} == {"1", "10", "01"}
    metrics = sheet["mixed"]
    assert metrics["comparisons"][0]["levels"] == ["01", "1"]
    assert len(metrics["losses"]) == 6
    assert metrics["intact"]["standard_errors"][0] == pytest.approx(1.414213562373)
