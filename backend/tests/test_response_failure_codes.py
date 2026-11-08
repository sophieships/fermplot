"""A response job fails, and its attempt ends, only with a declared reason."""

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import database_now
from app.core.response_job_status import RESPONSE_ATTEMPT_REASONS, ResponseFailureCode
from app.db.database import engine
from app.models.domain import ResponseJob, ResponseJobAttempt
from app.workers.response_control import finalize_attempt, finish_attempt
from tests.response_fixtures import _claim, _queued_jobs
from tests.response_fixtures import response_job_probe as response_job_probe
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]


def _fail(job_id, code: str):
    return (
        update(ResponseJob)
        .where(ResponseJob.id == job_id)
        .values(
            state="failed",
            failure_code=code,
            finished_at=ResponseJob.created_at,
            control_revision=ResponseJob.control_revision + 1,
        )
    )


@pytest.mark.parametrize("code", ["cap_not_applied", "preparation_refused"])
def test_the_database_refuses_an_undeclared_failure_code(response_job_probe, code):
    with engine.begin() as connection:
        job_id = response_job_probe.insert(connection, "running")

    with pytest.raises(IntegrityError) as refused, engine.begin() as connection:
        connection.execute(_fail(job_id, code))

    assert refused.value.orig.diag.constraint_name == "chk_response_jobs_failure_code"


def test_the_database_stores_every_declared_failure_code(response_job_probe):
    jobs = {}
    with engine.begin() as connection:
        for code in ResponseFailureCode:
            jobs[code] = response_job_probe.insert(connection, "running")
            connection.execute(_fail(jobs[code], code))

    with Session(engine) as db:
        assert {code: db.get(ResponseJob, job_id).failure_code for code, job_id in jobs.items()} == {
            code: code for code in ResponseFailureCode
        }


def test_finalizing_with_an_undeclared_code_leaves_the_attempt_and_job_alone(responses):
    client, job_engine, _actor, catalogue = responses
    _queued_jobs(client, job_engine, catalogue, runs=1)
    with Session(job_engine) as db:
        claimed = _claim(db)
        with pytest.raises(ValueError):
            finalize_attempt(
                db, job_id=claimed.job_id, attempt_id=claimed.attempt_id,
                token=claimed.token, code="cap_not_applied", exit_confirmed=True,
                backend_confirmed=True, actor_name="test",
            )
        db.rollback()
        assert db.get(ResponseJob, claimed.job_id).state == "running"
        assert db.get(ResponseJobAttempt, claimed.attempt_id).finished_at is None



def test_the_database_refuses_an_undeclared_attempt_reason(responses):
    client, job_engine, _actor, catalogue = responses
    _queued_jobs(client, job_engine, catalogue, runs=1)
    with Session(job_engine) as db:
        claimed = _claim(db)

    with pytest.raises(IntegrityError) as refused, Session(job_engine) as db:
        finish_attempt(
            db, claimed.attempt_id, claimed.token, reason="rendered", now=database_now(db)
        )
        db.commit()

    assert refused.value.orig.diag.constraint_name == "chk_response_job_attempts_reason"


def test_every_declared_attempt_reason_is_stored(responses):
    client, job_engine, _actor, catalogue = responses
    _queued_jobs(client, job_engine, catalogue, runs=len(RESPONSE_ATTEMPT_REASONS))
    attempts = {}
    with Session(job_engine) as db:
        for reason in RESPONSE_ATTEMPT_REASONS:
            claimed = _claim(db)
            finalize_attempt(
                db, job_id=claimed.job_id, attempt_id=claimed.attempt_id,
                token=claimed.token, code=reason, exit_confirmed=True,
                backend_confirmed=True, actor_name="test",
            )
            db.commit()
            attempts[reason] = claimed.attempt_id

        assert {
            reason: db.get(ResponseJobAttempt, attempt_id).terminal_reason
            for reason, attempt_id in attempts.items()
        } == {reason: reason for reason in RESPONSE_ATTEMPT_REASONS}
