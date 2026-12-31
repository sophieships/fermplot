"""Files dropped as one experiment, each promoted into a run the user named."""

from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Run
from tests.planning_fixtures import planning as planning
from tests.source_file_batch_fixtures import OTHER_LAYOUT, _drain, _readings, _staged
from tests.source_file_batch_fixtures import batching as batching
from tests.unit_resolution_support import keyed

pytestmark = pytest.mark.integration


def test_promotions_share_a_named_run_and_replay_only_its_confirmed_name(batching):
    client, engine = batching
    first = _staged(client, _readings(0.12), "controller.csv")
    other = _staged(client, OTHER_LAYOUT, "offline.csv")
    body = {"staged_file_id": first, "new_run_name": "Vessel 12", "timezone": "UTC"}
    headers = keyed({})
    created = client.post("/api/upload", data=body, headers=headers)
    assert created.status_code == 202, created.text
    run = created.json()["run_id"]
    with Session(engine) as db:
        assert db.get_one(Run, UUID(run)).name == "Vessel 12"
    assert client.post("/api/upload", data=body, headers=headers).json()["run_id"] == run
    changed = client.post(
        "/api/upload", data={**body, "new_run_name": "Vessel 13"}, headers=headers
    )
    assert changed.status_code == 409
    attached = client.post(
        "/api/upload",
        data={"staged_file_id": other, "run_id": run, "timezone": "UTC"},
        headers=keyed({}),
    )
    assert attached.json()["run_id"] == run


def test_only_failed_new_drop_runs_disappear_until_retried(batching):
    client, engine = batching
    failed = _staged(client, b"Time (h);pH\n0;7.0\n1;7.1\n", "invalid.csv")
    created = client.post(
        "/api/upload",
        data={"staged_file_id": failed, "new_run_name": "Pilot", "timezone": "UTC"},
        headers=keyed({}),
    )
    assert created.status_code == 202, created.text
    run = created.json()["run_id"]

    def listed():
        return {item["id"] for item in client.get("/api/runs").json()["runs"]}

    assert run in listed()
    _drain(engine, 1, refused=1)
    assert run not in listed()
    other = _staged(client, OTHER_LAYOUT, "valid.csv")
    attached = client.post(
        "/api/upload",
        data={"staged_file_id": other, "run_id": run, "timezone": "UTC"},
        headers=keyed({}),
    )
    assert attached.status_code == 202, attached.text
    _drain(engine, 1)
    assert run in listed()
