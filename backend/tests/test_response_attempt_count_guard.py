"""Only a claim changes a response job's attempt count."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.response_fixtures import claimed_job, response_job
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.integration, pytest.mark.core]

_REQUEUE = text(
    "UPDATE jobs SET state = 'queued', lease_token = NULL, lease_owner = NULL, "
    "lease_expires_at = NULL, claimed_at = NULL, sql_deadline_at = NULL, "
    "wall_deadline_at = NULL, control_revision = control_revision + 1, "
    "attempt_count = attempt_count + :added WHERE id = :id"
)


def test_a_requeue_written_in_plain_sql_cannot_change_the_attempt_count(responses):
    engine, claim = claimed_job(responses)

    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(_REQUEUE, {"added": 1, "id": claim.job_id})
    _, running = response_job(engine)
    with engine.begin() as connection:
        connection.execute(_REQUEUE, {"added": 0, "id": claim.job_id})

    _, requeued = response_job(engine)
    assert (running.state, running.attempt_count) == ("running", 1)
    assert (requeued.state, requeued.attempt_count) == ("queued", 1)
