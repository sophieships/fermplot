"""Requests and documents the analysis plan API tests share."""

from uuid import uuid4

from sqlalchemy.orm import Session

from app.models.domain import Experiment, Workspace
from tests.planning_fixtures import _create, _design_edit

EMPTY = {"schema_version": 1}
DIFFERENCE = {"schema_version": 1, "primary_question": "difference_from_control"}
FACTORS = {"factors": [{"name": "pH", "kind": "numeric", "dimensionless": True, "position": 1}]}


def _new_experiment(client):
    result = _create(client, key=str(uuid4()))
    assert result.status_code == 201, result.text
    return result.json()["result"]["id"]


def _read(client, experiment_id, **params):
    response = client.get(f"/api/experiments/{experiment_id}/analysis-plan", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _revise(client, experiment_id, document, **fields):
    fields.setdefault("change_reason", "protocol_update")
    return _design_edit(client, experiment_id, "analysis-plan", {"document": document, **fields})


def _foreign_experiment(engine):
    workspace_id, experiment_id = uuid4(), uuid4()
    with Session(engine) as db:
        db.add(Workspace(id=workspace_id, name="Other lab", slug="other-lab"))
        db.flush()
        db.add(Experiment(id=experiment_id, workspace_id=workspace_id, name="Other design"))
        db.commit()
    return experiment_id
