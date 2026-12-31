"""Planned conditions for the runs of an artifact study."""

from tests.artifact_fixtures import _put


def _condition_cells(study, name, values, *, position=1, levels=None):
    client, experiment_id = study.client, study.experiment_id
    path = f"/api/experiments/{experiment_id}"
    fields = (
        {"kind": "numeric", "dimensionless": True}
        if levels is None
        else {"kind": "categorical", "levels": levels}
    )
    factors = _put(
        client,
        experiment_id,
        "factors",
        {"factors": [{"name": name, "position": position, **fields}]},
    )
    assert factors.status_code == 200, factors.text
    factor = next(
        row["id"] for row in client.get(f"{path}/factors").json()["factors"] if row["name"] == name
    )
    units = {
        unit["current_run_id"]: unit["id"]
        for unit in client.get(f"{path}/design-units").json()["units"]
    }
    return [
        {
            "unit_id": units[str(run_id)],
            "factor_id": factor,
            "kind": "planned",
            "value_numeric" if levels is None else "value_categorical": value,
        }
        for run_id, value in zip(study.run_ids[: len(values)], values, strict=True)
    ]


def _assign(study, cells):
    response = _put(study.client, study.experiment_id, "conditions", {"assignments": cells})
    assert response.status_code == 200, response.text
