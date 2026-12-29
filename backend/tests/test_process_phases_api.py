"""PostgreSQL coverage for process phase commands and event anchor resolution."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AuditLog, ProcessPhase, RunEvent
from app.services.event_anchors import resolve_event_anchor_alignment_inputs
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, create_run, ingest_session, keyed

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("requires_postgres")]

START = datetime(2026, 8, 16, 12, tzinfo=timezone.utc)


@pytest.fixture
def technician_headers():
    return {"Authorization": ingest_session("technician")}


def test_create_run_phase_accepts_event_and_time_anchors(api_client, technician_headers):
    run_id = create_run("Feed run")
    with SessionLocal() as db:
        event = RunEvent(
            id=uuid4(), run_id=UUID(run_id), event_type="feed_start", event_ts_utc=START
        )
        db.add(event)
        event_id = str(event.id)
        db.commit()

    response = api_client().post(
        f"/api/runs/{run_id}/phases",
        headers=keyed(technician_headers),
        json={
            "phase_type": "Feed",
            "start_event_id": event_id,
            "start_time_hours": 12.0,
            "end_time_hours": 36.0,
            "metadata": {"feed": "glucose"},
        },
    )

    assert response.status_code == 201, response.text
    receipt = response.json()
    result = receipt["result"]
    assert result["data_revision"] == "1"
    with SessionLocal() as db:
        phase = db.get_one(ProcessPhase, UUID(result["id"]))
        assert (str(phase.run_id), phase.phase_type, str(phase.start_event_id)) == (
            run_id,
            "feed",
            event_id,
        )
        assert (phase.start_time_hours, phase.end_time_hours) == (12.0, 36.0)
        assert phase.phase_metadata == {"feed": "glucose"}
        audit = db.scalars(
            select(AuditLog).where(AuditLog.receipt_id == UUID(receipt["receipt_id"]))
        ).one()
        assert (audit.action, audit.target_type, audit.target_id) == (
            "create",
            "process_phase",
            str(phase.id),
        )


def test_list_run_phases_returns_only_the_requested_runs_intervals(api_client, principal_factory):
    ingest_session()
    run_id = create_run("Production run")
    other_run_id = create_run("Other run")
    with SessionLocal() as db:
        db.add_all(
            [
                ProcessPhase(run_id=UUID(run_id), phase_type="production", start_time_hours=8.0),
                ProcessPhase(run_id=UUID(run_id), phase_type="batch", start_time_hours=0.0),
                ProcessPhase(run_id=UUID(other_run_id), phase_type="feed", start_time_hours=4.0),
            ]
        )
        db.commit()

    viewer = principal_factory("viewer", workspace_id=INGEST_WORKSPACE_ID, roles=[])
    response = api_client(principal=viewer, authorization=viewer).get(f"/api/runs/{run_id}/phases")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["run_id"], body["total"]) == (run_id, 2)
    assert [(phase["phase_type"], phase["start_time_hours"]) for phase in body["phases"]] == [
        ("batch", 0.0),
        ("production", 8.0),
    ]


@pytest.fixture
def production_phase(technician_headers):
    run_id = UUID(create_run("Phase updates"))
    phase_id = uuid4()
    with SessionLocal() as db:
        db.add(
            ProcessPhase(
                id=phase_id,
                run_id=run_id,
                phase_type="production",
                start_time_hours=24.0,
                description="old note",
                phase_metadata={"operator": "a"},
            )
        )
        db.commit()
    return run_id, phase_id


@pytest.mark.core
def test_update_run_phase_hides_foreign_event_existence(
    api_client, technician_headers, production_phase
):
    run_id, phase_id = production_phase
    other_run_id = UUID(create_run("Foreign event run"))
    event_id = uuid4()
    with SessionLocal() as db:
        db.add(
            RunEvent(id=event_id, run_id=other_run_id, event_type="induction", event_ts_utc=START)
        )
        db.commit()

    client = api_client()
    for requested_event in (event_id, uuid4()):
        response = client.put(
            f"/api/runs/{run_id}/phases/{phase_id}",
            headers=keyed(technician_headers),
            json={"start_event_id": str(requested_event), "change_reason": "correction"},
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == {
            "code": "invalid_process_phase",
            "message": "start_event_id not found",
        }

    with SessionLocal() as db:
        assert db.get_one(ProcessPhase, phase_id).start_event_id is None


def test_update_run_phase_audits_description_and_metadata(
    api_client, technician_headers, production_phase
):
    run_id, phase_id = production_phase
    response = api_client().put(
        f"/api/runs/{run_id}/phases/{phase_id}",
        headers=keyed(technician_headers),
        json={
            "description": "new note",
            "metadata": {"operator": "b"},
            "change_reason": "correction",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["result"]["data_revision"] == "1"
    with SessionLocal() as db:
        phase = db.get_one(ProcessPhase, phase_id)
        audit = db.scalars(select(AuditLog).where(AuditLog.target_id == str(phase_id))).one()
        assert (phase.description, phase.phase_type, phase.phase_metadata) == (
            "new note",
            "production",
            {"operator": "b"},
        )
        before, after = audit.before_json, audit.after_json
        assert before is not None and after is not None
        assert (before["description"], before["metadata"]) == (
            "old note",
            {"operator": "a"},
        )
        assert (after["description"], after["metadata"]) == (
            "new note",
            {"operator": "b"},
        )


def test_event_anchor_alignment_selects_the_earliest_match_and_reports_missing_anchors():
    ingest_session()
    timed = create_run("Timed induction")
    missing = create_run("No induction")
    untimed = create_run("Untimed induction")
    run_ids = [timed, missing, untimed]

    with SessionLocal() as db:
        db.add_all(
            [
                RunEvent(run_id=UUID(untimed), event_type="induction"),
                RunEvent(run_id=UUID(missing), event_type="harvest", event_ts_utc=START),
                RunEvent(
                    run_id=UUID(timed),
                    event_type="induction",
                    event_ts_utc=START + timedelta(hours=2),
                ),
                RunEvent(run_id=UUID(timed), event_type=" Induction ", event_ts_utc=START),
            ]
        )
        db.commit()
        resolved = resolve_event_anchor_alignment_inputs(db, run_ids, "Induction")

    assert [(str(item.run_id), item.status, item.event_ts_utc) for item in resolved] == [
        (timed, "found", START),
        (missing, "missing", None),
        (untimed, "missing_timestamp", None),
    ]
