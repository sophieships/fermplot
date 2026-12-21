"""Initial design comparison against the golden API contract."""

from uuid import uuid4

import pytest

from tests.contract_conformance._harness import authorized_headers, check_case, registered, schema
from tests.planning_fixtures import (
    _mixed_preview,
    _planner_experiment,
    _planner_preview,
    _planner_request,
    _sizing_preview,
    _sizing_request,
)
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


@pytest.mark.parametrize(
    "operation",
    [
        registered(schema[PATH.replace("/preview", "/apply")]["post"]),
        registered(schema[PATH.replace("/preview", "/history")]["get"]),
    ],
)
@pytest.mark.parametrize("source", ["numeric", "mixed", "sizing"])
def test_adopt_and_read_design(operation, planning, source):
    client, _, actor = planning
    if source == "sizing":
        experiment = _planner_experiment(client)
        path, key, body, read = _sizing_preview(
            client, experiment, _sizing_request(client, experiment)
        )
        reviewed = read["any_one_loss"]["first_found"]
    else:
        if source == "mixed":
            experiment, request = _mixed_preview(client)
        else:
            experiment = _planner_experiment(client)
            request = _planner_request(client, experiment)
        path, key, body, reviewed = _planner_preview(client, experiment, request)
    headers = authorized_headers(actor)
    args = {}
    if operation.method == "get":
        result = client.post(path, json=body, headers=key)
        assert result.status_code == 200, result.text
    else:
        headers.update(key)
        args = {"body": body, "media_type": "application/json"}
    for identity, expected in ((str(uuid4()), 404), (experiment, 200)):
        case = operation.Case(path_parameters={"experiment_id": identity}, headers=headers, **args)
        result = check_case(case, client)
        assert result.status_code == expected, result.text
        if expected == 200 and operation.method == "get":
            assert result.json()["designs"][0]["proposal"] == reviewed
