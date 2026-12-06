"""Deferred work started from a browser session lives and dies with the session."""

from datetime import datetime, timedelta, timezone
from time import sleep

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.clock import statement_time
from app.core.tokens import session_ttl
from app.models.domain import SessionRevocationReason, User, UserSession
from app.services.sessions import (
    revoke_session,
    rotate_session,
    session_from_refresh_cookie,
    start_session,
)
from app.workers import response_control
from tests.response_fixtures import publish_next_response, response_job
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_response_history import _admit, _execute
from tests.test_response_history import history_fixture as history_fixture

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def signing_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "response-session-secret-of-enough-length")


def _signed_in(fixture, *, access_seconds: float) -> str:
    with Session(fixture.engine) as db:
        family, refresh = start_session(db, db.get(User, fixture.actor.id), request=None)
        fixture.actor.session_id = family.id
        db.commit()
    fixture.actor.credential_type = "session"
    fixture.actor.credential_expires_at = datetime.now(timezone.utc) + timedelta(
        seconds=access_seconds
    )
    return refresh


def test_a_job_queued_on_an_expiring_access_token_publishes_after_the_session_refreshes(
    history_fixture,
):
    fixture = history_fixture
    refresh = _signed_in(fixture, access_seconds=1)
    _admit(fixture)
    sleep(
        max(0, (fixture.actor.credential_expires_at - datetime.now(timezone.utc)).total_seconds())
        + 0.05
    )
    with Session(fixture.engine) as db:
        rotate_session(db, session_from_refresh_cookie(refresh))
        db.commit()

    publish_next_response(fixture)
    subject, job = response_job(fixture.engine)
    assert job.state == "succeeded" and subject.analysis_run_id is not None


def test_a_job_whose_session_signed_out_before_publication_is_refused(history_fixture):
    fixture = history_fixture
    _signed_in(fixture, access_seconds=900)
    _admit(fixture)
    with Session(fixture.engine) as db:
        assert revoke_session(
            db,
            fixture.actor.session_id,
            user_id=fixture.actor.id,
            reason=SessionRevocationReason.LOGOUT,
        )
        db.commit()

    refused, _ = _execute(fixture)

    assert refused.code == "authority_revoked"
    subject, job = response_job(fixture.engine)
    assert (job.state, job.error_code, subject.analysis_run_id) == (
        "failed",
        "authority_revoked",
        None,
    )


def test_a_job_whose_session_lifetime_ends_during_publication_is_refused(
    history_fixture, monkeypatch
):
    fixture = history_fixture
    _signed_in(fixture, access_seconds=900)
    _admit(fixture)
    publish = response_control.publish_job_outcome
    reached = []

    def lifetime_ends(db, *args):
        reached.append(fixture.actor.session_id)
        db.execute(
            update(UserSession)
            .where(UserSession.id == fixture.actor.session_id)
            .values(created_at=statement_time() - session_ttl())
        )
        return publish(db, *args)

    monkeypatch.setattr(response_control, "publish_job_outcome", lifetime_ends)
    refused, _ = _execute(fixture)

    assert reached == [fixture.actor.session_id]
    assert refused.code == "authority_revoked"
    subject, job = response_job(fixture.engine)
    assert (job.state, job.error_code, subject.analysis_run_id) == (
        "failed",
        "authority_revoked",
        None,
    )
