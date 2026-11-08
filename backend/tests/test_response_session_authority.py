"""Deferred work started from a browser session lives and dies with the session."""

from datetime import datetime, timedelta, timezone
from time import sleep

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ResponseJob, SessionRevocationReason, User
from app.services.sessions import (
    revoke_session,
    rotate_session,
    session_from_refresh_cookie,
    start_session,
)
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
    sleep(max(0, (fixture.actor.credential_expires_at - datetime.now(timezone.utc)).total_seconds()) + 0.05)
    with Session(fixture.engine) as db:
        rotate_session(db, session_from_refresh_cookie(refresh))
        db.commit()

    outcome, claimed = _execute(fixture)

    assert outcome == {"outcome": "published", "pointer_advanced": True}
    with Session(fixture.engine) as db:
        assert db.get(ResponseJob, claimed.job_id).state == "succeeded"


def test_a_job_whose_session_signed_out_before_publication_is_refused(history_fixture):
    fixture = history_fixture
    _signed_in(fixture, access_seconds=900)
    _admit(fixture)
    with Session(fixture.engine) as db:
        assert revoke_session(
            db, fixture.actor.session_id, user_id=fixture.actor.id, reason=SessionRevocationReason.LOGOUT
        )
        db.commit()

    outcome, claimed = _execute(fixture)

    assert outcome["outcome"] == "failed" and outcome["code"] == "authority_revoked"
    with Session(fixture.engine) as db:
        job = db.get(ResponseJob, claimed.job_id)
        assert job.state == "failed" and job.analysis_run_id is None
