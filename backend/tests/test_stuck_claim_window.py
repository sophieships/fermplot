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
CLAIM_WINDOW = pytest.mark.parametrize(
    ("claim_offset", "listed"), [(-MARGIN, False), (MARGIN, True)], ids=["inside", "outside"]
)


def _listed_after_backdating(
    guarded_database, backdate_row, family, *, waiting, claimed, claim_offset
):
    machine, requests, attempts, key = {
        "response": ("response_job", "response_jobs", "response_job_attempts", "job_id"),
        "artifact": (
            "artifact_request", "artifact_materialization_requests",
            "artifact_materialization_attempts", "request_id",
        ),
        "export": (
            "report_export", "report_export_requests", "report_export_attempts", "request_id",
        ),
    }[family]
    window = stuck_states.CLAIM_DEADLINES[family]
    backdate_row(requests, waiting, window + timedelta(hours=1), "created_at")
    backdate_row(attempts, claimed, window + claim_offset, "claimed_at")
    report = stuck_states.stuck_states(guarded_database.database_url, LIVE)
    return {
        row[key]: row["stuck"] for row in report["rows"] if row["machine"] == machine
    }


def _queued_id(engine, table):
    with Session(engine) as db:
        return db.scalar(text(f"SELECT id FROM {table} WHERE state = 'queued'"))


@CLAIM_WINDOW
def test_a_claim_window_decides_whether_a_waiting_response_job_is_listed(
    responses, guarded_database, backdate_row, claim_offset, listed
):
    client, engine, _actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=2)
    claimed = claim_under(engine, LIVE)
    waiting = _queued_id(engine, "response_jobs")

    rows = _listed_after_backdating(
        guarded_database, backdate_row, "response",
        waiting=waiting, claimed=claimed.attempt_id, claim_offset=claim_offset,
    )

    assert rows == ({str(waiting): "owner_absent"} if listed else {})


@CLAIM_WINDOW
def test_a_claim_window_decides_whether_a_waiting_materialization_request_is_listed(
    series_study, guarded_database, backdate_row, claim_offset, listed
):
    for _ in range(2):
        artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
        assert _async_refresh(series_study, artifact_id).status_code == 202
    with Session(series_study.engine) as db:
        claimed = claim_next_request(
            db, host=LIVE, supervisor_pid=os.getpid(), supervisor_start_ticks=1
        )
    waiting = _queued_id(series_study.engine, "artifact_materialization_requests")

    rows = _listed_after_backdating(
        guarded_database, backdate_row, "artifact",
        waiting=waiting, claimed=claimed.attempt_id, claim_offset=claim_offset,
    )

    assert rows == ({str(waiting): "owner_absent"} if listed else {})


@CLAIM_WINDOW
def test_a_claim_window_decides_whether_a_waiting_export_request_is_listed(
    exports, guarded_database, backdate_row, claim_offset, listed
):
    register_worker(exports.engine)
    for body in (None, {"format": "html"}):
        assert exports.request(body=body).status_code == 202
    with Session(exports.engine) as db:
        claimed = _claim_export(db)
    waiting = _queued_id(exports.engine, "report_export_requests")

    rows = _listed_after_backdating(
        guarded_database, backdate_row, "export",
        waiting=waiting, claimed=claimed.attempt_id, claim_offset=claim_offset,
    )

    assert rows == ({str(waiting): "owner_absent"} if listed else {})
