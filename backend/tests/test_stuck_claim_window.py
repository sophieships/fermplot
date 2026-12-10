"""A claim inside a kind's claim window hides its waiting jobs; one just outside does not."""

from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import stuck_states
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    claim_materialization,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)
from tests.response_fixtures import _queued_jobs, claim_response
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

MARGIN = timedelta(minutes=1)


def _response_queue(request):
    client, engine, _actor, catalogue = request.getfixturevalue("responses")
    _queued_jobs(client, engine, catalogue, runs=2)
    return engine, claim_response(engine).job_id


def _artifact_queue(request):
    study = request.getfixturevalue("series_study")
    artifact_ids = [_created_artifact(study, _timeseries_spec(study)) for _ in range(2)]
    for artifact_id in artifact_ids:
        assert _async_refresh(study, artifact_id).status_code == 202
    return study.engine, claim_materialization(study.engine).job_id


QUEUES = {"response": _response_queue, "artifact": _artifact_queue}


@pytest.mark.parametrize("kind", list(QUEUES))
@pytest.mark.parametrize(
    ("claim_offset", "listed"), [(-MARGIN, False), (MARGIN, True)], ids=["inside", "outside"]
)
def test_the_claim_window_decides_whether_a_waiting_job_is_listed(
    request, guarded_database, backdate_row, kind, claim_offset, listed
):
    engine, claimed = QUEUES[kind](request)
    with Session(engine) as db:
        waiting = db.scalar(text("SELECT id FROM jobs WHERE state = 'queued'"))
        setup_jobs = db.scalars(text("SELECT id FROM jobs WHERE state = 'succeeded'")).all()
    window = stuck_states.CLAIM_DEADLINE
    for job_id in setup_jobs:
        backdate_row("jobs", job_id, window + MARGIN, "claimed_at", "finished_at")
    backdate_row("jobs", waiting, window + timedelta(hours=1), "run_after")
    backdate_row("jobs", claimed, window + claim_offset, "claimed_at")

    report = stuck_states.stuck_states(guarded_database.database_url)

    rows = {row["job_id"]: row["stuck"] for row in report["rows"] if row["machine"] == "job"}
    assert rows == ({str(waiting): "owner_absent"} if listed else {})
