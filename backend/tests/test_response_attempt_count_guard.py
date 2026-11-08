"""Only a claim changes a response job's attempt count."""

import pytest
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError

from app.db.database import engine
from app.models.domain import ResponseJob
from tests.response_fixtures import response_job_probe as response_job_probe
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.integration, pytest.mark.core]

_MOVES = {
    "requeue": ("running", {"state": "queued"}),
    "cancel": (
        "queued",
        {"state": "cancelled", "cancel_requested_at": func.now(), "finished_at": func.now()},
    ),
    "fail": (
        "running",
        {"state": "failed", "failure_code": "internal_error", "finished_at": func.now()},
    ),
}


def _move(job_id, values: dict, attempts):
    return (
        update(ResponseJob)
        .where(ResponseJob.id == job_id)
        .values(
            **values,
            attempt_count=attempts,
            control_revision=ResponseJob.control_revision + 1,
        )
    )


@pytest.mark.parametrize("move", sorted(_MOVES))
def test_a_move_other_than_a_claim_cannot_change_the_attempt_count(response_job_probe, move):
    source, values = _MOVES[move]
    with engine.begin() as connection:
        job_id = response_job_probe.insert(connection, source)

    with pytest.raises(IntegrityError) as refused, engine.begin() as connection:
        connection.execute(_move(job_id, values, ResponseJob.attempt_count + 1))

    assert f"invalid response job transition {source} -> {values['state']}" in str(
        refused.value.orig
    )


@pytest.mark.parametrize("move", sorted(_MOVES))
def test_a_move_other_than_a_claim_keeps_the_attempt_count(response_job_probe, move):
    source, values = _MOVES[move]
    with engine.begin() as connection:
        job_id = response_job_probe.insert(connection, source)
        before = connection.execute(
            ResponseJob.__table__.select().where(ResponseJob.id == job_id)
        ).one()
        connection.execute(_move(job_id, values, ResponseJob.attempt_count))
        after = connection.execute(
            ResponseJob.__table__.select().where(ResponseJob.id == job_id)
        ).one()

    assert (after.state, after.attempt_count) == (values["state"], before.attempt_count)
