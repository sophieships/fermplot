"""Recorded factors follow a run between its bindings in an experiment."""

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ConditionAssignment, ExperimentChange, ExperimentUnitBinding
from tests.planning_fixtures import (
    _binding_command,
    _design_edit,
    _design_seed,
    _execution_rows,
    _move_request,
    _unassign_command,
)
from tests.planning_fixtures import planning as planning

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("action", ["reassign", "move", "swap"])
def test_recorded_values_follow_the_run_to_its_new_binding(planning, action):
    client, engine, _ = planning
    experiment, factors, units = _design_seed(client)
    path = f"/api/experiments/{experiment}"
    first, second = (unit["id"] for unit in units)
    values = ["7.1", "8.2"] if action == "swap" else ["7.1"]
    runs = _execution_rows(engine, statuses=("completed",) * len(values))
    initial_units = [first, second][: len(runs)]
    destination_units = [second, first][: len(runs)]
    initial = _binding_command(
        client,
        experiment,
        {
            "bindings": [
                {"run_id": run, "unit_id": unit}
                for run, unit in zip(runs, initial_units, strict=True)
            ]
        },
    )
    assert initial.status_code == 200, initial.text
    entered = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": unit,
                    "factor_id": factors[0]["id"],
                    "kind": "recorded",
                    "value_numeric": value,
                    "provenance": f"Run log {value}",
                }
                for unit, value in zip(initial_units, values, strict=True)
            ]
        },
    )
    assert entered.status_code == 200, entered.text
    originals = {
        row["value_numeric"]: row for row in client.get(path + "/conditions").json()["assignments"]
    }
    if action == "reassign":
        unassigned = _unassign_command(client, experiment, runs[0])
        assert unassigned.status_code == 200, unassigned.text
        assert client.get(path + "/conditions").json()["assignments"] == []
        changed = _binding_command(
            client, experiment, {"bindings": [{"run_id": runs[0], "unit_id": second}]}
        )
    else:
        changed, _ = _move_request(
            client,
            [
                {
                    "run_id": run,
                    "expected_home_experiment_id": experiment,
                    "experiment_id": experiment,
                    "unit_id": unit,
                }
                for run, unit in zip(runs, destination_units, strict=True)
            ],
        )
    assert changed.status_code == 200, changed.text
    rows = client.get(path + "/matrix", params={"condition_kind": "recorded"}).json()["rows"]
    carried = {row["id"]: row["unit"]["conditions"] for row in rows}
    assert {run: [item["value_numeric"] for item in items] for run, items in carried.items()} == (
        {runs[0]: ["7.1"], runs[1]: ["8.2"]} if action == "swap" else {runs[0]: ["7.1"]}
    )
    with Session(engine) as db:
        for run, (item,) in carried.items():
            original = originals[item["value_numeric"]]
            previous = db.get_one(ConditionAssignment, original["id"])
            new = db.get_one(ConditionAssignment, item["id"])
            change = db.get_one(ExperimentChange, new.change_id)
            assert str(change.receipt_id) == changed.json()["receipt_id"]
            assert change.after_snapshot["bindings"][run]["carried_assignments"] == {
                item["id"]: original["id"]
            }
            assert previous.binding_id != new.binding_id and previous.superseded_at is None
            assert db.get_one(ExperimentUnitBinding, previous.binding_id).unbound_at is not None
            assert new.factor_version_id == previous.factor_version_id
            assert new.provenance == f"Run log {item['value_numeric']}"
    corrected = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": second,
                    "factor_id": factors[0]["id"],
                    "kind": "recorded",
                    "value_numeric": "7.4",
                    "provenance": "Run log 7.1",
                    "reason": "Transcription error",
                }
            ]
        },
    )
    assert corrected.status_code == 200, corrected.text
    (current,) = client.get(path + "/conditions", params={"unit_id": second}).json()["assignments"]
    assert (current["binding_id"], current["value_numeric"]) == (
        carried[runs[0]][0]["binding_id"],
        "7.4",
    )

    if action == "reassign":
        cleared = _design_edit(
            client,
            experiment,
            "conditions",
            {
                "assignments": [
                    {
                        "unit_id": second,
                        "factor_id": factors[0]["id"],
                        "kind": "recorded",
                        "clear": True,
                        "reason": "Invalid reading",
                    }
                ]
            },
        )
        assert cleared.status_code == 200, cleared.text
        unassigned = _unassign_command(client, experiment, runs[0])
        assert unassigned.status_code == 200, unassigned.text
        rebound = _binding_command(
            client, experiment, {"bindings": [{"run_id": runs[0], "unit_id": first}]}
        )
        assert rebound.status_code == 200, rebound.text
        assert client.get(path + "/conditions").json()["assignments"] == []
