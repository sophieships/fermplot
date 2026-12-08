"""Database enforcement of successful response publication."""

from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.job_status import JobState
from app.workers import job_queue
from app.workers.job_queue import transact
from tests.response_fixtures import (
    _queued_jobs,
    claim_response,
)
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration

_OUTCOME = "has a result exactly when its job succeeded"
_PUBLISH = text(
    "UPDATE response_jobs SET analysis_run_id = :execution, analysis_result_id = :result"
    " WHERE id = :job"
)


def _stored_result(connection, run_id) -> tuple[UUID, UUID]:
    """Insert a completed analysis run and its result on ``run_id``; return both ids."""
    execution_id = connection.execute(
        text(
            "INSERT INTO analysis_runs (workspace_id, run_id, analysis_type, method_version) "
            "SELECT workspace_id, id, 'growth_peak', 'legacy:v4' FROM runs WHERE id = :run_id "
            "RETURNING id"
        ),
        {"run_id": run_id},
    ).scalar_one()
    result_id = connection.execute(
        text(
            "INSERT INTO analysis_results (analysis_run_id, result_type) "
            "VALUES (:id, 'growth_rate') RETURNING id"
        ),
        {"id": execution_id},
    ).scalar_one()
    return execution_id, result_id


@pytest.mark.core
def test_a_response_job_has_a_result_exactly_when_its_job_succeeded(responses):
    client, engine, _actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=2)
    claim = claim_response(engine)
    with engine.begin() as connection:
        subjects = connection.execute(text("SELECT id, run_id FROM response_jobs")).all()
        results = {job: _stored_result(connection, run_id) for job, run_id in subjects}
    waiting = next(job for job in results if job != claim.job_id)

    def published(job):
        execution, result = results[job]
        return {"job": job, "execution": execution, "result": result}

    with pytest.raises(IntegrityError, match=_OUTCOME):
        transact(engine, lambda db: job_queue.finish(db, claim, JobState.SUCCEEDED))
    with pytest.raises(IntegrityError, match=_OUTCOME), engine.begin() as connection:
        connection.execute(_PUBLISH, published(waiting))

    def publish_and_finish(db):
        db.execute(_PUBLISH, published(claim.job_id))
        return job_queue.finish(db, claim, JobState.SUCCEEDED)

    assert transact(engine, publish_and_finish) == "succeeded"
    with engine.connect() as connection:
        states = dict(connection.execute(text("SELECT id, state FROM jobs")).all())
    assert states == {claim.job_id: "succeeded", waiting: "queued"}
