"""Current workspace authority for receipted ingestion publication."""

from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal, engine
from app.models.domain import CurationAction, Role, Run, WorkspaceMembership
from tests.ingestion_job_fixtures import ingestion_job_loop
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    channel_rows,
    create_run,
    ingest,
    ingest_session,
    keyed,
    mapping_for,
    prepare_ingest_env,
    remove_ingest_membership,
    session_user,
)

pytestmark = pytest.mark.integration

GLUCOSE = "Glucose (g/L)"


@pytest.fixture
def ingested_source(requires_postgres, client, monkeypatch, tmp_path):
    prepare_ingest_env(monkeypatch, tmp_path)
    auth = ingest_session("scientist")
    run_id = create_run("Ingestion authority")
    completed = ingest(
        client,
        auth,
        "authority.csv",
        f"Time (h),{GLUCOSE},pH\n0,1.5,7.0\n1,1.25,6.8\n",
        run_id,
    )
    return {"Authorization": auth}, run_id, completed


def _job_detail(client, headers, job_id) -> dict:
    detail = client.get(f"/api/ingestions/{job_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    return detail.json()


def test_reprocess_refuses_revoked_authority_and_another_member_can_retry(client, ingested_source):
    headers, run_id, ingested = ingested_source
    retrying = {"Authorization": ingest_session("technician")}
    original_revision = int(ingested["result"]["data_revision"])
    original_rows = [row.id for row in channel_rows(run_id, GLUCOSE)]
    assert original_rows
    queued = client.post(
        f"/api/ingestions/{ingested['data_source_id']}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed(headers),
    )
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["id"]
    remove_ingest_membership(headers["Authorization"])

    loop = ingestion_job_loop(engine)
    assert loop.run_once()

    outcome = _job_detail(client, retrying, job_id)
    assert (outcome["status"], outcome["error_code"], outcome["result"]) == (
        "dead_letter",
        "authority_revoked",
        None,
    )
    assert outcome["retry_allowed"] is True
    assert [row.id for row in channel_rows(run_id, GLUCOSE)] == original_rows
    with SessionLocal() as db:
        assert db.get_one(Run, UUID(run_id)).data_revision == original_revision

    retried = client.post(f"/api/ingestions/{job_id}/retry", headers=keyed(retrying))
    assert retried.status_code == 202, retried.text
    assert retried.json()["id"] == job_id
    assert loop.run_once()
    completed = _job_detail(client, retrying, job_id)
    assert completed["status"] == "completed"
    assert int(completed["result"]["data_revision"]) == original_revision + 1


@pytest.mark.parametrize("operation", ["remap", "reverse"])
def test_queued_curation_requires_scientist_authority_to_publish(
    client, ingested_source, operation
):
    headers, run_id, ingested = ingested_source
    loop = ingestion_job_loop(engine)
    remap = client.post(
        f"/api/curation/data-sources/{ingested['data_source_id']}/columns/remap-metric",
        json={
            "column_name": "pH",
            "measurement_type_code": "temperature",
            "reason": "Probe identity",
            "change_reason": "data_curation",
        },
        headers=keyed(headers),
    )
    assert remap.status_code == 202, remap.text
    job_id = remap.json()["result"]["id"]
    if operation == "reverse":
        assert loop.run_once()
        action_id = _job_detail(client, headers, job_id)["curation_action_id"]
        reverse = client.post(
            f"/api/curation/actions/{action_id}/reverse",
            json={"reason": "Restore the pH mapping", "change_reason": "data_curation"},
            headers=keyed(headers),
        )
        assert reverse.status_code == 202, reverse.text
        job_id = reverse.json()["result"]["id"]
    original_metric = mapping_for(run_id, "pH").measurement_type_id
    with SessionLocal() as db, db.begin():
        original_revision = db.get_one(Run, UUID(run_id)).data_revision
        original_actions = db.execute(select(CurationAction.id, CurationAction.status)).all()
        membership = db.scalars(
            select(WorkspaceMembership).where(
                WorkspaceMembership.workspace_id == INGEST_WORKSPACE_ID,
                WorkspaceMembership.user_id == session_user(headers["Authorization"]),
            )
        ).one()
        membership.role_id = db.scalars(select(Role.id).where(Role.name == "technician")).one()

    assert loop.run_once()

    outcome = _job_detail(client, headers, job_id)
    assert (outcome["status"], outcome["error_code"]) == ("dead_letter", "authority_revoked")
    assert outcome["curation_action_id"] is None
    assert outcome["retry_allowed"] is False
    assert mapping_for(run_id, "pH").measurement_type_id == original_metric
    with SessionLocal() as db:
        assert db.get_one(Run, UUID(run_id)).data_revision == original_revision
        assert (
            db.execute(select(CurationAction.id, CurationAction.status)).all() == original_actions
        )
