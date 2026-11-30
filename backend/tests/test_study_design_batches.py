"""Design batches refuse repeated identities and record each condition cell in the activity."""

import pytest

from tests.planning_fixtures import (
    _counts,
    _design_edit,
    _design_seed,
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
    client, _, _ = planning
    experiment_id, factors, units = _design_seed(client)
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
