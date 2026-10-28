"""Golden-contract coverage for experiment design and retained milestones."""

from uuid import uuid4

import pytest
from hypothesis import given

from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.planning_fixtures import _design_edit, _design_seed, _transition

pytestmark = pytest.mark.integration
OPERATIONS = [
    op for op in operations(tag="experiments")
    if any(f"/{part}" in op.path for part in (
        "conditions", "design-units", "factors", "matrix", "reference-runs",
        "completion-snapshots",
    ))
]


@pytest.fixture
def design_world(series_study, authed_client):
    client = authed_client(series_study)
    experiment_id, factors, units = _design_seed(client)
    assigned = _design_edit(client, experiment_id, "conditions", {"assignments": [{
        "unit_id": units[0]["id"], "factor_id": factors[0]["id"],
        "kind": "planned", "value_numeric": "7.2",
    }]})
    assert assigned.status_code == 200, assigned.text
    referenced = client.post(
        f"/api/experiments/{experiment_id}/reference-runs",
        headers={
            **authorized_headers(series_study.actor),
            "Idempotency-Key": str(uuid4()),
            "If-Match": client.get(f"/api/experiments/{experiment_id}").headers["ETag"],
        },
        json={"run_id": str(series_study.run_ids[0]), "label": "Reference", "position": 1},
    )
    assert referenced.status_code == 200, referenced.text
    completed = _transition(client, series_study.experiment_id, {
        "action": "complete", "conclusion": "Observed completion.",
        "acknowledge_incomplete": True, "reason": "No authored responses.",
    })
    assert completed.status_code == 200, completed.text
    snapshots = client.get(
        f"/api/experiments/{series_study.experiment_id}/completion-snapshots"
    )
    assert snapshots.status_code == 200, snapshots.text
    return client, experiment_id, snapshots.json()["snapshots"][0]["id"]


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_experiments_design(operation, series_study, design_world, ids):
    client, experiment_id, snapshot_id = design_world
    snapshot_operation = "/completion-snapshots" in operation.path
    identifiers = ids(
        series_study,
        experiment_id=series_study.experiment_id if snapshot_operation else experiment_id,
        snapshot_id=snapshot_id,
    )
    headers = authorized_headers(series_study.actor)

    def prepare(case, client):
        if case.method.upper() in {"POST", "PUT"}:
            case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
            parent = case.path_parameters["experiment_id"]
            response = client.get(f"/api/experiments/{parent}")
            if response.status_code == 200:
                case.headers["If-Match"] = response.headers["ETag"]

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    missing()
    if any(body.is_negatable for body in operation.body):
        invalid()
