"""The stuck-state report lists every waiting state past its deadline or without its owner."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.attempt_policies import FamilyPolicy
from app.core.clock import utc_now
from app.db import stuck_states
from app.services.scientific_admission import admit_preparation
from app.models.domain import ResponseJobAttempt
from app.workers import export_control
from app.workers.process_identity import HostIdentity
from app.workers.response_control import finalize_attempt
from app.workers.screening import ScreeningImportWorker
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    series_study as series_study,
)
from tests.export_control_fixtures import _claim as _claim_export
from tests.preview_fixtures import _backdate_admissions
from tests.report_export_fixtures import exports as exports, register_worker
from tests.response_fixtures import _queued_jobs, claim_under, responses as responses
from tests.response_fixtures import backdate_attempt as backdate_attempt
from tests.screening_fixtures import (
    _commit,
    _culture_csv,
    _mapping,
    _preview,
    _study,
    _wells,
    screening as screening,
)

pytestmark = [pytest.mark.core, pytest.mark.integration]

LIVE = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026532001, service_instance_id=uuid4())
HOUR_AGO = timedelta(hours=1)


def _stuck(database_url, machine):
    report = stuck_states.stuck_states(database_url, LIVE)
    return [row for row in report["rows"] if row["machine"] == machine]


def _unproven_retry(engine, backdate_attempt, *, age):
    claimed = claim_under(engine, LIVE)
    backdate_attempt(ResponseJobAttempt, claimed.attempt_id, age)
    with Session(engine) as db:
        state = finalize_attempt(
            db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=claimed.token,
            code="supervisor_lost", exit_confirmed=False, backend_confirmed=True,
            actor_name="test",
        )
        db.commit()
    assert state == "running"
    return claimed


def test_a_live_namespace_attempt_whose_exit_is_unproven_past_its_lease_is_listed(
    responses, guarded_database, backdate_attempt
):
    client, engine, _actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=2)
    overdue = _unproven_retry(engine, backdate_attempt, age=HOUR_AGO)
    _unproven_retry(engine, backdate_attempt, age=timedelta(0))

    attempts = _stuck(guarded_database.database_url, "contained_attempt")

    assert [(row["attempt_id"], row["stuck"], row["owner_id"]) for row in attempts] == [
        (str(overdue.attempt_id), "past_deadline", str(overdue.job_id))
    ]
    assert attempts[0]["terminal_reason"] == "supervisor_lost"
    assert attempts[0]["exit_confirmed"] is False


def test_a_queued_response_job_nothing_claims_is_listed_once_the_claim_deadline_passes(
    responses, guarded_database, monkeypatch
):
    client, engine, _actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        job_id = db.scalar(text("SELECT id FROM response_jobs WHERE state = 'queued'"))

    assert _stuck(guarded_database.database_url, "response_job") == []

    monkeypatch.setitem(stuck_states.CLAIM_DEADLINES, "response", timedelta(0))
    jobs = _stuck(guarded_database.database_url, "response_job")
    assert [(row["job_id"], row["stuck"]) for row in jobs] == [(str(job_id), "owner_absent")]


def test_a_claim_older_than_the_claim_deadline_does_not_hide_a_queued_response_job(
    responses, guarded_database, monkeypatch
):
    client, engine, _actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=2)
    claimed = claim_under(engine, LIVE)
    with Session(engine) as db:
        waiting = db.scalar(text("SELECT id FROM response_jobs WHERE state = 'queued'"))

    monkeypatch.setitem(stuck_states.CLAIM_DEADLINES, "response", timedelta(0))
    jobs = _stuck(guarded_database.database_url, "response_job")

    assert waiting != claimed.job_id
    assert [(row["job_id"], row["stuck"]) for row in jobs] == [(str(waiting), "owner_absent")]


def test_a_queued_materialization_request_nothing_claims_is_listed(
    series_study, guarded_database, monkeypatch
):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = accepted.json()["result"]["id"]

    assert _stuck(guarded_database.database_url, "artifact_request") == []

    monkeypatch.setitem(stuck_states.CLAIM_DEADLINES, "artifact", timedelta(0))
    requests = _stuck(guarded_database.database_url, "artifact_request")
    assert [(row["request_id"], row["stuck"]) for row in requests] == [
        (request_id, "owner_absent")
    ]


def test_export_requests_without_a_worker_or_past_their_lease_are_listed(
    exports, guarded_database, monkeypatch
):
    register_worker(exports.engine)
    claimed = exports.request()
    assert claimed.status_code == 202, claimed.text
    waiting = exports.request(body={"format": "html"})
    assert waiting.status_code == 202, waiting.text
    assert _stuck(guarded_database.database_url, "report_export") == []

    with monkeypatch.context() as patch:
        patch.setattr(export_control, "utc_now", lambda: utc_now() - HOUR_AGO)
        with Session(exports.engine) as db:
            assert str(_claim_export(db).request_id) == claimed.json()["result"]["id"]
    with Session(exports.engine) as db:
        db.execute(text("DELETE FROM report_export_workers"))
        db.commit()

    rows = {
        row["request_id"]: row["stuck"]
        for row in _stuck(guarded_database.database_url, "report_export")
    }
    assert rows == {
        claimed.json()["result"]["id"]: "past_deadline",
        waiting.json()["result"]["id"]: "owner_absent",
    }


def test_screening_batches_past_their_claim_or_lease_are_listed(
    screening, guarded_database
):
    client, engine, catalogue = screening
    batches = []
    for plate in ("P1", "P2", "P3"):
        wells = _wells(2, 12)
        experiment_id = _study(engine, placements=[f"{plate}/{well}" for well in wells])
        preview = _preview(
            client, experiment_id, _culture_csv(wells, plate=plate), _mapping(catalogue)
        )
        assert preview.status_code == 200, preview.text
        assert _commit(client, preview.json(), key=f"commit-{plate}").status_code == 202
        batches.append(UUID(preview.json()["batch_id"]))
    lapsed, overdue, fresh = batches
    with Session(engine) as db:
        db.execute(
            text("UPDATE screening_import_batches SET available_at = now() + interval '1 day'"
                 " WHERE id <> :lapsed"),
            {"lapsed": lapsed},
        )
        db.commit()
        claimed = ScreeningImportWorker(
            db, worker_id="lost", policy=FamilyPolicy(max_attempts=3, lease_seconds=-3600)
        ).claim_next()
        assert claimed[0].id == lapsed
        db.execute(
            text("UPDATE screening_import_batches SET available_at = now() - interval '1 hour'"
                 " WHERE id = :overdue"),
            {"overdue": overdue},
        )
        db.execute(
            text("UPDATE screening_import_batches SET available_at = now() WHERE id = :fresh"),
            {"fresh": fresh},
        )
        db.commit()

    rows = {
        row["batch_id"]: (row["state"], row["stuck"])
        for row in _stuck(guarded_database.database_url, "screening_batch")
    }
    assert rows == {
        str(lapsed): ("running", "past_deadline"),
        str(overdue): ("queued", "past_deadline"),
    }


def test_a_preparation_admission_the_sweep_left_past_its_expiry_is_listed(
    responses, guarded_database
):
    _client, engine, actor, _catalogue = responses
    workspace_id = actor.active_workspace.id
    with Session(engine) as db:
        stale = admit_preparation(
            db, workspace_id=workspace_id, principal_id=uuid4(), ttl_seconds=10
        ).id
        admit_preparation(
            db, workspace_id=workspace_id, principal_id=uuid4(), ttl_seconds=10
        )
        _backdate_admissions(db, HOUR_AGO, [stale])
        db.commit()

    admissions = _stuck(guarded_database.database_url, "preparation_admission")

    assert [(row["admission_id"], row["stuck"]) for row in admissions] == [
        (str(stale), "past_deadline")
    ]
