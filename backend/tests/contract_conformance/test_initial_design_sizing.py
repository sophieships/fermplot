"""Execute a sizing request against the golden OpenAPI document."""

import pytest

from tests.contract_conformance._harness import authorized_headers, check_case, registered, schema
from tests.planning_fixtures import _planner_experiment, _sizing_request
from tests.planning_fixtures import planning as planning

pytestmark = pytest.mark.integration
PATH = "/api/experiments/{experiment_id}/design-proposals/sizing"


@pytest.mark.parametrize("operation", [registered(schema[PATH]["post"])])
def test_initial_design_sizing(operation, planning):
    client, _, actor = planning
    experiment = _planner_experiment(client)
    case = operation.Case(
        path_parameters={"experiment_id": experiment},
        body=_sizing_request(client, experiment),
        media_type="application/json",
        headers=authorized_headers(actor),
    )
    result = check_case(case, client)
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["intact"]["first_found"]["count"] == 16
    protected = body["any_one_loss"]["first_found"]
    assert len(protected["runs"]) == 17
    assert protected["metrics"][1]["worst_loss_probability"] == pytest.approx(0.8234253774)
