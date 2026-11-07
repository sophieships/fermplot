"""Every writer that edits a study refuses one the lifecycle has closed."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import Experiment

from tests.planning_fixtures import planning as planning, _execution_rows, _move_request
from tests.response_fixtures import responses as responses, _activate_plan, _recompute
from tests.response_fixtures import _titer_selection
from tests.screening_fixtures import screening as screening, _commit, _mapping, _preview, _publish
from tests.screening_fixtures import _study

pytestmark = pytest.mark.integration

_CLOSED = [
    ("legacy", "prototype", "experiment_legacy_unclassified"),
    ("completed", None, "experiment_not_editable"),
    ("archived", None, "experiment_not_editable"),
]
_CSV = "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n"


def _complete(engine, experiment_id):
    with Session(engine) as db:
        for source, target in (("planned", "active"), ("active", "completed")):
            db.query(Experiment).filter(
                Experiment.id == experiment_id, Experiment.status == source
            ).update({"status": target})
        db.commit()


@pytest.mark.parametrize(
    "status, legacy, editable",
    [("planned", None, True), ("active", None, True)] + [row[:2] + (False,) for row in _CLOSED],
)
def test_the_experiment_read_carries_its_editability(planning, status, legacy, editable):
    client, engine, _ = planning
    experiment_id = uuid4()
    with Session(engine) as db:
        db.add(Experiment(
            id=experiment_id, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Study",
            status=status, legacy_status=legacy,
        ))
        db.commit()
    assert client.get(f"/api/experiments/{experiment_id}").json()["editable"] is editable
    listed = client.get("/api/experiments").json()["experiments"]
    assert [row["editable"] for row in listed if row["id"] == str(experiment_id)] == [editable]


@pytest.mark.parametrize("status, legacy, code", _CLOSED)
def test_a_move_into_a_closed_study_is_refused(planning, status, legacy, code):
    client, engine, _ = planning
    destination = uuid4()
    with Session(engine) as db:
        db.add(Experiment(
            id=destination, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Closed",
            status=status, legacy_status=legacy,
        ))
        db.commit()
    run_id = _execution_rows(engine)[0]
    refused, _ = _move_request(client, [{
        "run_id": run_id, "expected_home_experiment_id": None,
        "experiment_id": str(destination), "unit": {"sample_role": "control"},
    }])
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == code


@pytest.mark.parametrize("status", ["completed", "archived", "legacy"])
def test_a_screening_preview_into_a_closed_study_is_refused(screening, status):
    client, engine, catalogue = screening
    experiment_id = _study(
        engine,
        placements=["P1/A01"],
        status=status,
        legacy_status="prototype" if status == "legacy" else None,
    )
    refused = _preview(client, experiment_id, _CSV, _mapping(catalogue))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "experiment_not_editable"


def test_a_screening_batch_whose_study_closed_before_publication_fails(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    admitted = _preview(client, experiment_id, _CSV, _mapping(catalogue)).json()
    assert _commit(client, admitted).status_code == 202
    _complete(engine, experiment_id)
    outcome = _publish(engine)
    assert (outcome.state, outcome.failure_code) == ("failed", "experiment_not_editable")


def test_a_recompute_on_a_closed_study_is_refused(responses):
    client, engine, _, catalogue = responses
    experiment_id, selection, _ = _titer_selection(client, engine, catalogue)
    _activate_plan(engine, catalogue)
    _complete(engine, experiment_id)
    refused = _recompute(client, experiment_id, selection)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "experiment_not_editable"
