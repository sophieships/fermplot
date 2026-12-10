"""Planned-unit and home-run capacity at the 500 boundary through the command routes."""

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Run
from tests.planning_fixtures import (
    _binding_command,
    _create,
    _design_edit,
    _design_seed,
    _execution_rows,
    _move_request,
)
from tests.planning_fixtures import (
    planning as planning,
)

pytestmark = pytest.mark.integration


def _units(count, start):
    return {
        "units": [
            {"label": f"Unit {position}", "sample_role": "treatment", "position": position}
            for position in range(start, start + count)
        ]
    }


def test_design_units_fill_to_500_and_refuse_the_501st(planning):
    client, _, _ = planning
    experiment_id = _create(client).json()["result"]["id"]

    oversized = _design_edit(client, experiment_id, "design-units", _units(501, 1))
    assert oversized.status_code == 422, oversized.text

    first = _design_edit(client, experiment_id, "design-units", _units(499, 1))
    assert first.status_code == 200, first.text
    five_hundredth = _design_edit(client, experiment_id, "design-units", _units(1, 500))
    assert five_hundredth.status_code == 200, five_hundredth.text

    refused = _design_edit(client, experiment_id, "design-units", _units(1, 501))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "experiment_capacity_exceeded", "limit": 500}
    page = client.get(f"/api/experiments/{experiment_id}/design-units", params={"limit": 1})
    assert page.json()["total"] == 500


def test_bindings_fill_homes_to_500_and_refuse_the_501st(planning):
    client, engine, _ = planning
    experiment_id, _, units = _design_seed(client)
    _execution_rows(engine, statuses=("completed",) * 499, experiment_id=experiment_id)
    fill, overflow = _execution_rows(engine, statuses=("completed", "completed"))

    accepted = _binding_command(
        client, experiment_id, {"bindings": [{"run_id": fill, "unit_id": units[0]["id"]}]}
    )
    assert accepted.status_code == 200, accepted.text

    refused = _binding_command(
        client, experiment_id, {"bindings": [{"run_id": overflow, "unit_id": units[1]["id"]}]}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "experiment_capacity_exceeded", "limit": 500}


def test_a_move_into_a_full_study_is_refused_and_leaves_the_run_where_it_was(planning):
    client, engine, _ = planning
    destination = _create(client).json()["result"]["id"]
    _execution_rows(engine, statuses=("completed",) * 500, experiment_id=destination)
    (run_id,) = _execution_rows(engine)

    refused, _ = _move_request(
        client,
        [
            {
                "run_id": run_id,
                "expected_home_experiment_id": None,
                "experiment_id": destination,
                "unit": {"sample_role": "treatment"},
            }
        ],
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "experiment_capacity_exceeded", "limit": 500}
    with Session(engine) as db:
        assert db.get_one(Run, run_id).experiment_id is None
    units = client.get(f"/api/experiments/{destination}/design-units", params={"limit": 1})
    assert units.json()["total"] == 0
