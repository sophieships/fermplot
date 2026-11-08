"""A claim inside a queue's claim window hides its waiting rows; one just outside does not."""

import os
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import stuck_states
from app.workers.artifact_control import claim_next_request
from app.workers.process_identity import HostIdentity
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    series_study as series_study,
)
from tests.export_control_fixtures import _claim as _claim_export
from tests.report_export_fixtures import exports as exports, register_worker
from tests.response_fixtures import _queued_jobs, claim_under, responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

LIVE = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026532001, service_instance_id=uuid4())
MARGIN = timedelta(minutes=1)


def _response_queue(request):
    client, engine, _actor, catalogue = request.getfixturevalue("responses")
    _queued_jobs(client, engine, catalogue, runs=2)
    return engine, claim_under(engine, LIVE)


def _artifact_queue(request):
    study = request.getfixturevalue("series_study")
    for _ in range(2):
        artifact_id = _created_artifact(study, _timeseries_spec(study))
        assert _async_refresh(study, artifact_id).status_code == 202
    with Session(study.engine) as db:
        return study.engine, claim_next_request(
            db, host=LIVE, supervisor_pid=os.getpid(), supervisor_start_ticks=1
        )


def _export_queue(request):
    exports = request.getfixturevalue("exports")
    register_worker(exports.engine)
    for body in (None, {"format": "html"}):
        assert exports.request(body=body).status_code == 202
    with Session(exports.engine) as db:
        return exports.engine, _claim_export(db)


QUEUES = {
    "response": (_response_queue, "response_job", "response_jobs", "response_job_attempts"),
    "artifact": (
        _artifact_queue, "artifact_request", "artifact_materialization_requests",
        "artifact_materialization_attempts",
    ),
    "export": (_export_queue, "report_export", "report_export_requests", "report_export_attempts"),
}


@pytest.mark.parametrize("family", list(QUEUES))
@pytest.mark.parametrize(
    ("claim_offset", "listed"), [(-MARGIN, False), (MARGIN, True)], ids=["inside", "outside"]
)
def test_the_claim_window_decides_whether_a_waiting_queue_row_is_listed(
    request, guarded_database, backdate_row, family, claim_offset, listed
):
    queue, machine, requests, attempts = QUEUES[family]
    engine, claimed = queue(request)
    with Session(engine) as db:
        waiting = db.scalar(text(f"SELECT id FROM {requests} WHERE state = 'queued'"))
    window = stuck_states.CLAIM_DEADLINES[family]
    backdate_row(requests, waiting, window + timedelta(hours=1), "created_at")
    backdate_row(attempts, claimed.attempt_id, window + claim_offset, "claimed_at")

    report = stuck_states.stuck_states(guarded_database.database_url, LIVE)

    key = "job_id" if family == "response" else "request_id"
    rows = {row[key]: row["stuck"] for row in report["rows"] if row["machine"] == machine}
    assert rows == ({str(waiting): "owner_absent"} if listed else {})
