"""Design batches refuse repeated identities and record each condition cell in the activity."""

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ConditionAssignment, FactorDefinitionVersion
from tests.planning_fixtures import (
    _binding_command,
    _counts,
    _design_edit,
    _design_seed,
    _execution_rows,
)
from tests.planning_fixtures import (
    planning as planning,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("path", "field", "read", "change"),
    [
        ("design-units", "units", "units", {"label": "Renamed"}),
        ("factors", "factors", "factors", {"position": 9}),
    ],
)
def test_a_batch_naming_one_item_twice_is_refused_and_changes_nothing(
    planning, path, field, read, change
):
    client, engine, _ = planning
    experiment_id, factors, units = _design_seed(client)
    item_id = {"units": units, "factors": factors}[field][0]["id"]
    before = client.get(f"/api/experiments/{experiment_id}/{path}").json()[read]
    counts = _counts(engine)

    refused = _design_edit(
        client, experiment_id, path, {field: [{"id": item_id, **change}, {"id": item_id}]}
    )

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "design_validation_failed",
        "errors": [{"pointer": f"/{field}/1/id", "code": "duplicate_id"}],
        "error_total": 1,
    }
    assert client.get(f"/api/experiments/{experiment_id}/{path}").json()[read] == before
    assert _counts(engine) == counts


def test_the_activity_records_each_condition_cell_before_and_after(planning):
    client, engine, _ = planning
    experiment_id, factors, units = _design_seed(client)
    (run_id,) = _execution_rows(engine)
    bound = _binding_command(
        client, experiment_id, {"bindings": [{"run_id": run_id, "unit_id": units[0]["id"]}]}
    )
    assert bound.status_code == 200, bound.text
    numeric = factors[0]
    cell = {"unit_id": units[0]["id"], "factor_id": numeric["id"], "kind": "recorded"}
    key = f"{units[0]['id']}:{numeric['id']}:recorded"

    first = _design_edit(
        client,
        experiment_id,
        "conditions",
        {"assignments": [{**cell, "value_numeric": "7.1", "provenance": "batch record"}]},
    )
    assert first.status_code == 200, first.text
    (stored,) = client.get(f"/api/experiments/{experiment_id}/conditions").json()["assignments"]
    corrected = _design_edit(
        client,
        experiment_id,
        "conditions",
        {
            "assignments": [
                {
                    **cell,
                    "value_numeric": "7.3",
                    "provenance": "batch record",
                    "reason": "transcription correction",
                }
            ]
        },
    )
    assert corrected.status_code == 200, corrected.text

    changes = client.get(f"/api/experiments/{experiment_id}/activity?limit=2").json()["changes"]
    correction, recorded = (change["after"]["assignments"][key] for change in changes)
    pinned = {
        "unit_id": units[0]["id"],
        "binding_id": stored["binding_id"],
        "factor_id": numeric["id"],
        "factor_version_id": numeric["active_version"]["id"],
        "kind": "recorded",
        "value_categorical": None,
        "provenance": "batch record",
    }
    assert recorded == {**pinned, "id": stored["id"], "value_numeric": "7.1", "reason": None}
    assert changes[1]["before"]["assignments"] == {key: None}
    assert correction == {
        **pinned,
        "id": correction["id"],
        "value_numeric": "7.3",
        "reason": "transcription correction",
    }
    assert correction["id"] != stored["id"]
    assert changes[0]["before"]["assignments"][key] == recorded


def test_design_versions_pin_conditions_and_keep_recorded_history(planning):

    client, engine, _ = planning
    experiment_id, factors, units = _design_seed(client)
    run_id = _execution_rows(engine)[0]
    bound = _binding_command(
        client, experiment_id, {"bindings": [{"run_id": run_id, "unit_id": units[0]["id"]}]}
    )
    assert bound.status_code == 200, bound.text
    numeric, category = factors
    cell = {"unit_id": units[0]["id"], "factor_id": numeric["id"]}
    first = _design_edit(
        client,
        experiment_id,
        "conditions",
        {
            "assignments": [
                {**cell, "kind": "planned", "value_numeric": "7.20"},
                {**cell, "kind": "recorded", "value_numeric": "7.1", "provenance": "batch record"},
            ]
        },
    )
    assert first.status_code == 200, first.text
    assert first.json()["result"]["context_revision"] == "5"
    edited = _design_edit(
        client,
        experiment_id,
        "factors",
        {
            "factors": [
                {"id": numeric["id"], "name": "Initial pH"},
                {"id": category["id"], "levels": ["A", "C"]},
            ]
        },
    )
    assert edited.status_code == 200, edited.text
    retained = client.get(f"/api/experiments/{experiment_id}/conditions").json()["assignments"]
    assert {row["factor_version"]["name"] for row in retained} == {"pH"}
    assert {row["factor_version"]["id"] for row in retained} == {numeric["active_version"]["id"]}
    correction = {
        "assignments": [
            {
                **cell,
                "kind": "recorded",
                "value_numeric": "7.3",
                "provenance": "batch record",
                "reason": "transcription correction",
            }
        ]
    }
    corrected = _design_edit(client, experiment_id, "conditions", correction)
    assert corrected.status_code == 200, corrected.text
    current = client.get(f"/api/experiments/{experiment_id}/conditions?kind=recorded").json()
    assert current["total"] == 1
    assert current["assignments"][0]["value_numeric"] == "7.3"
    assert current["assignments"][0]["factor_version"]["name"] == "Initial pH"
    with Session(engine) as db:
        assert db.query(ConditionAssignment).count() == 3
        assert (
            db.query(ConditionAssignment)
            .filter(ConditionAssignment.superseded_at.is_not(None))
            .count()
            == 1
        )
        assert db.query(FactorDefinitionVersion).count() == 4
    cleared = _design_edit(
        client,
        experiment_id,
        "conditions",
        {"assignments": [{**cell, "kind": "recorded", "clear": True, "reason": "invalid source"}]},
    )
    assert cleared.status_code == 200, cleared.text
    assert (
        client.get(f"/api/experiments/{experiment_id}/conditions?kind=recorded").json()["total"]
        == 0
    )
