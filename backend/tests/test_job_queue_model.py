"""Several logical workers drive the real job queue against a model of its protocol.

Each worker runs its transactions on its own sessions. A worker may hold the claimed
row FOR KEY SHARE on an open science session, as ingestion does, and a crash ends
that session's backend. The clock advances by moving a running job's claim stamps
back, which locks the table, so it runs only while no science session is open.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.core.attempt_policies import FamilyPolicy
from app.core.job_status import JobState
from app.models.domain import Job
from app.schemas.auth import Principal
from app.services.jobs import NewJob
from app.workers import job_kinds, job_queue
from app.workers.job_kinds import JobKind, register_kind
from app.workers.job_queue import JobClaim, JobRefused, transact
from tests.planning_fixtures import planning as planning
from tests.response_fixtures import wait_until
from tests.test_job_queue import _cancel, _enqueue, _lapse, _stored

pytestmark = pytest.mark.integration

_MAX_ATTEMPTS = 2
_WORKERS = ("w1", "w2", "w3")
_JOBS = 3
_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
_RETRYABLE = "flaky"
_PERMANENT = "broken"
_POLICY = FamilyPolicy(max_attempts=_MAX_ATTEMPTS, lease_seconds=60)
_SETTINGS = settings(
    max_examples=int(os.environ.get("JOB_QUEUE_MODEL_EXAMPLES", "30")),
    stateful_step_count=int(os.environ.get("JOB_QUEUE_MODEL_STEPS", "30")),
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


@dataclass
class Expected:
    """What the protocol says one job row holds."""

    enqueued: int
    state: str = "queued"
    token: UUID | None = None
    attempts: int = 0
    lapsed: bool = False
    cancel_requested: bool = False
    held_by: str | None = None
    publications: int = 0


@dataclass
class Worker:
    """One logical worker process: its current claim and its open science session."""

    claim: JobClaim | None = None
    science: Session | None = None


class JobQueueMachine(RuleBasedStateMachine):
    """Enqueue, claim, renew, hold, publish, fail, cancel, crash, lapse and reap."""

    engine: Engine
    actor: Principal
    kind: JobKind
    backdate_row: Callable[..., None]

    def __init__(self) -> None:
        super().__init__()
        self.jobs: dict[UUID, Expected] = {}
        self.workers = {name: Worker() for name in _WORKERS}
        self.ended: dict[UUID, str] = {}

    @initialize()
    def empty_queue(self) -> None:
        with Session(self.engine) as db:
            db.execute(text("DELETE FROM jobs"))
            db.commit()

    def teardown(self) -> None:
        for name in _WORKERS:
            self._close_science(name)
        with Session(self.engine) as db:
            db.execute(text("DELETE FROM jobs"))
            db.commit()

    def _transact[Result](self, work: Callable[[Session], Result]) -> Result:
        return transact(self.engine, work)

    def _claim_of(self, name: str) -> JobClaim:
        claim = self.workers[name].claim
        assert claim is not None
        return claim

    def _claimed(self) -> list[str]:
        return [name for name, worker in self.workers.items() if worker.claim is not None]

    def _idle(self) -> list[str]:
        return [name for name, worker in self.workers.items() if worker.claim is None]

    def _running(self) -> list[UUID]:
        return [job_id for job_id, job in self.jobs.items() if job.state == "running"]

    def _current(self, name: str) -> bool:
        claim = self.workers[name].claim
        return claim is not None and self.jobs[claim.job_id].token == claim.token

    def _expected_refusal(self, claim: JobClaim) -> str | None:
        job = self.jobs[claim.job_id]
        if job.token != claim.token:
            return "lease_lost"
        if job.cancel_requested:
            return "cancelled"
        if job.lapsed:
            return "lease_expired"
        return None

    def _science_open(self) -> bool:
        return any(worker.science is not None for worker in self.workers.values())

    def _drop_hold(self, name: str) -> None:
        self.workers[name].science = None
        for job in self.jobs.values():
            if job.held_by == name:
                job.held_by = None

    def _close_science(self, name: str) -> None:
        science = self.workers[name].science
        if science is not None:
            science.rollback()
            science.close()
            self._drop_hold(name)

    def _end_claim(self, name: str) -> JobClaim:
        claim = self._claim_of(name)
        self._close_science(name)
        self.workers[name].claim = None
        return claim

    def _settle(self, job: Expected, state: str) -> None:
        job.state, job.token, job.lapsed, job.held_by = state, None, False, None

    def _route(self, job: Expected, retryable: bool) -> None:
        if job.cancel_requested:
            self._settle(job, "cancelled")
        elif retryable and job.attempts < _MAX_ATTEMPTS:
            self._settle(job, "queued")
        else:
            self._settle(job, "failed")

    def _expect_release(self, job: Expected, code: str) -> None:
        self._route(job, job.lapsed or code == _RETRYABLE)

    @precondition(lambda self: len(self.jobs) < _JOBS)
    @rule()
    def enqueue(self) -> None:
        (job_id,) = _enqueue(
            self.engine, self.actor, NewJob(kind=self.kind.name, max_attempts=_MAX_ATTEMPTS)
        )
        self.jobs[job_id] = Expected(enqueued=len(self.jobs))

    @precondition(lambda self: self._idle())
    @rule(data=st.data())
    def claim(self, data) -> None:
        name = data.draw(st.sampled_from(self._idle()))
        claimed = self._transact(lambda db: job_queue.claim(db, self.kind, owner=name))
        due = sorted(
            (job.enqueued, job_id) for job_id, job in self.jobs.items() if job.state == "queued"
        )
        if not due:
            assert claimed is None
            return
        job = self.jobs[due[0][1]]
        assert claimed is not None and claimed.job_id == due[0][1]
        job.state, job.token, job.lapsed = "running", claimed.token, False
        job.attempts += 1
        assert claimed.attempt == job.attempts
        self.workers[name].claim = claimed

    def _check_heartbeat(self, name: str) -> None:
        claim = self._claim_of(name)
        expected = self._expected_refusal(claim)
        before = _stored(self.engine, claim.job_id).lease_expires_at if expected is None else None
        refusal = self._transact(lambda db: job_queue.heartbeat(db, claim))
        assert refusal == expected
        if expected is None:
            after = _stored(self.engine, claim.job_id).lease_expires_at
            assert before is not None and after is not None and after > before

    @precondition(lambda self: self._claimed())
    @rule(data=st.data())
    def heartbeat(self, data) -> None:
        self._check_heartbeat(data.draw(st.sampled_from(self._claimed())))

    @precondition(lambda self: self._claimed())
    @rule(data=st.data())
    def hold(self, data) -> None:
        """Take ingestion's FOR KEY SHARE on the claimed row and keep the session open."""
        name = data.draw(st.sampled_from(self._claimed()))
        worker, claim = self.workers[name], self._claim_of(name)
        if worker.science is not None:
            return
        science = Session(self.engine)
        held = science.execute(
            text("SELECT 1 FROM jobs WHERE id = :job_id AND lease_token = :token FOR KEY SHARE"),
            {"job_id": claim.job_id, "token": claim.token},
        ).first()
        assert (held is not None) == self._current(name)
        if held is None:
            science.close()
            worker.claim = None
            return
        worker.science = science
        self.jobs[claim.job_id].held_by = name
        self._check_heartbeat(name)

    @precondition(lambda self: self._claimed())
    @rule(data=st.data())
    def publish(self, data) -> None:
        """Publish as ``_publish`` does: on the held session if any, else on a new one."""
        name = data.draw(st.sampled_from(self._claimed()))
        worker, claim = self.workers[name], self._claim_of(name)
        job = self.jobs[claim.job_id]
        expected = self._expected_refusal(claim)
        db = worker.science or Session(self.engine)
        try:
            if expected is None:
                job_queue.publishable(db, claim)
                assert job_queue.finish(db, claim, JobState.SUCCEEDED) == "succeeded"
                db.commit()
            else:
                with pytest.raises(JobRefused) as refused:
                    job_queue.publishable(db, claim)
                assert refused.value.code == expected
        finally:
            db.close()
            self._end_claim(name)
        if expected is None:
            job.publications += 1
            self._settle(job, "succeeded")
            return
        released = self._transact(lambda db: job_queue.release(db, claim, expected))
        if expected == "lease_lost":
            assert released is None
            return
        self._expect_release(job, expected)
        assert released == job.state

    @precondition(lambda self: self._claimed())
    @rule(data=st.data(), retryable=st.booleans())
    def fail(self, data, retryable: bool) -> None:
        name = data.draw(st.sampled_from(self._claimed()))
        current = self._current(name)
        claim = self._end_claim(name)
        code = _RETRYABLE if retryable else _PERMANENT
        released = self._transact(lambda db: job_queue.release(db, claim, code))
        if not current:
            assert released is None
            return
        job = self.jobs[claim.job_id]
        self._expect_release(job, code)
        assert released == job.state

    @precondition(lambda self: self._claimed())
    @rule(data=st.data())
    def fail_permanently(self, data) -> None:
        """End the claim through ``finish`` as ingestion does, even past its lease."""
        name = data.draw(st.sampled_from(self._claimed()))
        current = self._current(name)
        claim = self._end_claim(name)
        ended = self._transact(
            lambda db: job_queue.finish(db, claim, JobState.FAILED, error_code=_PERMANENT)
        )
        if not current:
            assert ended is None
            return
        assert ended == "failed"
        self._settle(self.jobs[claim.job_id], "failed")

    @precondition(lambda self: any(job.held_by is None for job in self.jobs.values()))
    @rule(data=st.data())
    def cancel(self, data) -> None:
        """Request cancellation; a held row would make it wait out the lock timeout."""
        job_id = data.draw(
            st.sampled_from([job_id for job_id, job in self.jobs.items() if job.held_by is None])
        )
        job = self.jobs[job_id]
        _cancel(self.engine, self.actor, job_id)
        if job.state == "queued":
            job.cancel_requested = True
            self._settle(job, "cancelled")
        elif job.state == "running":
            job.cancel_requested = True

    @precondition(lambda self: self._claimed())
    @rule(data=st.data())
    def crash(self, data) -> None:
        """The worker process dies; PostgreSQL ends its science session and its locks."""
        name = data.draw(st.sampled_from(self._claimed()))
        worker = self.workers[name]
        if worker.science is not None:
            pid = worker.science.execute(text("SELECT pg_backend_pid()")).scalar_one()
            with Session(self.engine) as db:
                assert db.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})

            def gone() -> bool:
                with Session(self.engine) as db:
                    return not db.scalar(
                        text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"),
                        {"pid": pid},
                    )

            wait_until(gone, timeout=10)
            worker.science.connection().invalidate()
            worker.science.close()
            self._drop_hold(name)
        worker.claim = None

    @precondition(lambda self: self._running() and not self._science_open())
    @rule(data=st.data())
    def lapse(self, data) -> None:
        job_id = data.draw(st.sampled_from(self._running()))
        _lapse(self.backdate_row, job_id, 61)
        self.jobs[job_id].lapsed = True

    @precondition(lambda self: self._running())
    @rule(name=st.sampled_from(_WORKERS))
    def reap(self, name: str) -> None:
        """Reap from ``name``'s process, whose own claim its reaper leaves alone."""
        claim = self.workers[name].claim
        own = claim.token if claim is not None else None
        recovered = self._transact(lambda db: job_queue.reap(db, running={own}))
        expected = 0
        for job in self.jobs.values():
            if job.state == "running" and job.lapsed and job.held_by is None and job.token != own:
                self._route(job, True)
                expected += 1
        assert recovered == expected

    @invariant()
    def rows_match_the_protocol(self) -> None:
        with Session(self.engine) as db:
            rows = {job.id: job for job in db.scalars(select(Job)).all()}
        assert rows.keys() == self.jobs.keys()
        for job_id, job in self.jobs.items():
            row = rows[job_id]
            assert (
                row.state,
                row.lease_token,
                row.attempt_count,
                row.cancel_requested_at is not None,
            ) == (job.state, job.token, job.attempts, job.cancel_requested)
            assert row.attempt_count <= row.max_attempts
            if row.state in _TERMINAL:
                assert self.ended.setdefault(job_id, row.state) == row.state
            else:
                assert job_id not in self.ended

    @invariant()
    def a_job_publishes_once_at_most_and_only_without_a_cancel_request(self) -> None:
        for job in self.jobs.values():
            assert job.publications == (1 if job.state == "succeeded" else 0)
            assert not (job.cancel_requested and job.state == "succeeded")

    @invariant()
    def only_the_current_claim_holds_its_row(self) -> None:
        for name, worker in self.workers.items():
            if worker.science is not None:
                assert self._current(name)


def test_the_queue_keeps_its_protocol_under_interleaved_workers(
    planning, backdate_row, monkeypatch
):
    _, engine, actor = planning
    monkeypatch.setattr(job_kinds, "_KINDS", {})
    kind = register_kind(
        JobKind(
            name="model_probe",
            body=lambda *_args, **_kwargs: None,
            policy=_POLICY,
            retryable=frozenset({_RETRYABLE}),
        )
    )
    bound = {
        "engine": engine,
        "actor": actor,
        "kind": kind,
        "backdate_row": staticmethod(backdate_row),
    }
    machine = type("BoundJobQueueMachine", (JobQueueMachine,), bound)
    run_state_machine_as_test(machine, settings=_SETTINGS)
