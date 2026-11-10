"""The stuck-state report lists every waiting state past its deadline or without its owner."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db import stuck_states
from app.services.scientific_admission import admit_preparation
from app.models.domain import ResponseJobAttempt
from app.workers.process_identity import HostIdentity
from app.workers.response_control import finalize_attempt
from tests.preview_fixtures import _backdate_admissions
from tests.response_fixtures import _queued_jobs, claim_under, responses as responses
from tests.response_fixtures import backdate_attempt as backdate_attempt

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
