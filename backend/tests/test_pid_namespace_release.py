"""Releasing a dead PID namespace refuses while the host refers to it, then finalises its attempts."""

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ResponseJob, ResponseJobAttempt
from app.workers import response_control
from app.workers.stranded_release import NamespaceInUse, release_pid_namespace
from app.workers.process_identity import HostIdentity
from tests.response_fixtures import FakeProc, _queued_jobs, claim_under, responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

DEAD = 4026532456
BOOT = uuid4()
HOST_PROCESS = (1, ("pid:[4026531836]", ""))


def _attempts(engine):
    with Session(engine) as db:
        rows = db.execute(
            select(
                ResponseJobAttempt.id, ResponseJobAttempt.released_at.is_not(None),
                ResponseJobAttempt.terminal_reason, ResponseJobAttempt.exit_confirmed_at.is_not(None),
                ResponseJob.state,
            ).join(ResponseJob, ResponseJob.id == ResponseJobAttempt.job_id)
        ).all()
    return {attempt_id: tuple(rest) for attempt_id, *rest in rows}


@pytest.fixture
def stranded(responses, monkeypatch):
    client, engine, _actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=3)
    monkeypatch.setattr(response_control, "ACTIVE_LIMIT_PER_WORKSPACE", 3)
    dead = claim_under(engine, HostIdentity(BOOT, DEAD, uuid4()))
    live = claim_under(engine, HostIdentity(BOOT, 4026532001, uuid4()))
    other_boot = claim_under(engine, HostIdentity(uuid4(), DEAD, uuid4()))
    return engine, dead.attempt_id, live.attempt_id, other_boot.attempt_id


@pytest.mark.parametrize(
    "holder",
    [(40, (f"pid:[{DEAD}]", "")),
     (41, ("pid:[4026531836]", f"9 1 0:4 pid:[{DEAD}] /run/holder/pid rw - nsfs nsfs rw\n"))],
    ids=["member process", "bind mount"],
)
def test_a_reference_on_the_host_refuses_and_changes_nothing(stranded, holder):
    engine = stranded[0]
    before = _attempts(engine)

    with pytest.raises(NamespaceInUse) as refusal:
        release_pid_namespace(
            engine, inode=DEAD, boot_id=BOOT, proc=FakeProc(dict([HOST_PROCESS, holder]))
        )

    assert refusal.value.inode == DEAD
    assert str(DEAD) in str(refusal.value)
    assert f"process {holder[0]}" in str(refusal.value)
    assert _attempts(engine) == before


def test_a_proven_dead_namespace_releases_its_attempts_once_as_supervisor_lost(stranded):
    engine, dead, live, other_boot = stranded
    proc = FakeProc(dict([HOST_PROCESS]))
    before = _attempts(engine)

    result = release_pid_namespace(engine, inode=DEAD, boot_id=BOOT, proc=proc)

    assert result["released"] == [{"family": "response", "attempt_id": str(dead)}]
    assert result["retained_backend_unconfirmed"] == []
    after = _attempts(engine)
    assert after[dead] == (True, "supervisor_lost", True, "queued")
    assert after[live] == before[live] and after[other_boot] == before[other_boot]

    again = release_pid_namespace(engine, inode=DEAD, boot_id=BOOT, proc=proc)

    assert again["released"] == [] and again["retained_backend_unconfirmed"] == []
    assert _attempts(engine) == after
