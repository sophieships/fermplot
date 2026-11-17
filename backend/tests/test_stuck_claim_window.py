"""A claim inside a queue's claim window hides its waiting rows; one just outside does not."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import stuck_states
from app.workers.process_identity import HostIdentity
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    claim_materialization,
    series_study as series_study,
)
from tests.response_fixtures import _queued_jobs, claim_under, responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

LIVE = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026532001, service_instance_id=uuid4())
MARGIN = timedelta(minutes=1)


def _response_queue(request):
    client, engine, _actor, catalogue = request.getfixturevalue("responses")
    _queued_jobs(client, engine, catalogue, runs=2)
    return engine, claim_under(engine, LIVE).attempt_id


def _job_queue(request):
    study = request.getfixturevalue("series_study")
    for _ in range(2):
        artifact_id = _created_artifact(study, _timeseries_spec(study))
        assert _async_refresh(study, artifact_id).status_code == 202
    return study.engine, claim_materialization(study.engine).job_id


QUEUES = {
    "response": (
        _response_queue, "response_job", "response_jobs", "response_job_attempts", "created_at"
    ),
    "job": (_job_queue, "job", "jobs", "jobs", "run_after"),
}


@pytest.mark.parametrize("family", list(QUEUES))
@pytest.mark.parametrize(
    ("claim_offset", "listed"), [(-MARGIN, False), (MARGIN, True)], ids=["inside", "outside"]
)
def test_the_claim_window_decides_whether_a_waiting_queue_row_is_listed(
    request, guarded_database, backdate_row, family, claim_offset, listed
):
    queue, machine, requests, attempts, queued_since = QUEUES[family]
    engine, claimed = queue(request)
    with Session(engine) as db:
        waiting = db.scalar(text(f"SELECT id FROM {requests} WHERE state = 'queued'"))
    window = stuck_states.CLAIM_DEADLINES[family]
    backdate_row(requests, waiting, window + timedelta(hours=1), queued_since)
    backdate_row(attempts, claimed, window + claim_offset, "claimed_at")

    report = stuck_states.stuck_states(guarded_database.database_url)

    rows = {row["job_id"]: row["stuck"] for row in report["rows"] if row["machine"] == machine}
    assert rows == ({str(waiting): "owner_absent"} if listed else {})
