"""The stranded-attempt report lists work no live watchdog can recover and changes nothing."""

import json
import sys
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import stranded_attempts
from app.models.domain import ResponseJob, ResponseJobAttempt
from app.workers import response_control
from app.workers.process_identity import HostIdentity
from app.workers.response_control import claim_next_attempt
from tests.response_fixtures import _queued_jobs, responses as responses

pytestmark = pytest.mark.integration


def _claim_under(engine, host):
    with Session(engine) as db:
        return claim_next_attempt(db, host=host, supervisor_pid=4242, supervisor_start_ticks=1)


def _snapshot(engine):
    with Session(engine) as db:
        attempts = db.execute(
            select(ResponseJobAttempt.id, ResponseJobAttempt.released_at, ResponseJobAttempt.finished_at)
        ).all()
        jobs = db.execute(select(ResponseJob.id, ResponseJob.state, ResponseJob.control_revision)).all()
    return sorted(map(tuple, attempts)), sorted(map(tuple, jobs))


def test_report_lists_attempts_from_another_boot_or_namespace_without_writing(
    responses, guarded_database, monkeypatch, capsys
):
    client, engine, actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=3)
    monkeypatch.setattr(response_control, "ACTIVE_LIMIT_PER_WORKSPACE", 3)
    live = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026532001, service_instance_id=uuid4())
    local = _claim_under(engine, live)
    other_namespace = _claim_under(
        engine, HostIdentity(live.boot_id, 4026532002, uuid4())
    )
    other_boot = _claim_under(engine, HostIdentity(uuid4(), live.pid_namespace_inode, uuid4()))
    before = _snapshot(engine)

    monkeypatch.setenv("DATABASE_URL", guarded_database.database_url)
    monkeypatch.setattr(sys, "argv", [
        "stranded_attempts", "--boot-id", str(live.boot_id),
        "--pid-namespace-inode", str(live.pid_namespace_inode),
    ])
    assert stranded_attempts.main() == 0
    report = json.loads(capsys.readouterr().out)

    listed = {attempt["attempt_id"]: attempt for attempt in report["attempts"]}
    assert set(listed) == {str(other_namespace.attempt_id), str(other_boot.attempt_id)}
    assert str(local.attempt_id) not in listed
    assert listed[str(other_namespace.attempt_id)]["differs"] == "pid_namespace"
    assert listed[str(other_boot.attempt_id)]["differs"] == "boot"
    assert listed[str(other_boot.attempt_id)]["owner_id"] == str(other_boot.job_id)
    assert report["counts"] == {"response": 2, "preview": 0, "artifact": 0}
    assert _snapshot(engine) == before


def test_report_requires_both_identity_options_or_neither(guarded_database, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", guarded_database.database_url)
    monkeypatch.setattr(sys, "argv", ["stranded_attempts", "--boot-id", str(uuid4())])
    with pytest.raises(SystemExit) as refused:
        stranded_attempts.main()
    assert refused.value.code == 2
    assert "together" in capsys.readouterr().err
