"""Shared admission, claim and request helpers for the response preview suites.

The preview fixture and the helpers that stand in for the worker's preview loop live
here and are imported by every suite that drives a preview.
"""

from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from functools import partial
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.core.attempt_policies import FAMILY_POLICIES
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import Job, PreviewJob, ScientificPreparationAdmission, WorkspaceMembership
from app.schemas.response_preview import ResponsePreviewRequest
from app.services import response_preview as service
from app.services.response_preview import admit_preview
from app.workers import job_backends, job_queue
from app.workers.job_loop import KindLoop
from app.workers.job_queue import JobClaim, transact
from app.workers.preview_control import PREVIEW_KIND, run_attempt
from tests.response_fixtures import _activate_plan, _experiment_with_runs, _spec

_CLAIM_TIMES = ("claimed_at", "lease_expires_at", "sql_deadline_at", "wall_deadline_at")
HOUR = timedelta(hours=1)


def _admissions(engine) -> list[ScientificPreparationAdmission]:
    with Session(engine) as db:
        return list(db.scalars(select(ScientificPreparationAdmission)).all())


def _fail(engine, claim, *, backend_confirmed=True) -> str:
    return transact(
        engine,
        lambda db: job_queue.release(
            db, claim, "preview_internal_error", backend_confirmed=backend_confirmed
        ),
    )


def _age_admissions(db) -> None:
    db.execute(
        text(
            "UPDATE scientific_preparation_admissions SET"
            " admitted_at = now() - interval '10 min',"
            " expires_at = now() - interval '5 min'"
        )
    )


def _backdate_admissions(db, age: timedelta, admission_ids) -> None:
    """Move these admissions ``age`` behind where the database clock put them."""
    db.execute(
        text(
            "UPDATE scientific_preparation_admissions SET admitted_at = admitted_at - :age,"
            " expires_at = expires_at - :age WHERE id = ANY(:ids)"
        ),
        {"age": age, "ids": list(admission_ids)},
    )


def claim_preview(engine, **policy) -> JobClaim | None:
    """Claim the next queued preview job, as the worker's loop would."""
    kind = replace(PREVIEW_KIND, policy=replace(PREVIEW_KIND.policy, **policy))
    return transact(engine, lambda db: job_queue.claim(db, kind, owner="preview-test"))


def _register_backend(engine, claim: JobClaim) -> None:
    with engine.connect() as backend:
        assert transact(
            engine,
            lambda db: job_backends.register_backend(
                db, claim, backend, "fermplot-response-preview:test"
            ),
        )


def _claim_with_backend(engine, *, limit: int | None = None) -> list[JobClaim]:
    """Claim queued previews and register a backend on each, as a body does before it reads."""
    claims = []
    while limit is None or len(claims) < limit:
        claim = claim_preview(engine)
        if claim is None:
            break
        _register_backend(engine, claim)
        claims.append(claim)
    return claims


def preview_loop(engine, storage_root, body=None, **policy) -> KindLoop:
    """Return the worker's preview loop on ``engine``, running ``body`` or the real job."""
    url = engine.url.render_as_string(hide_password=False)
    kind = replace(
        PREVIEW_KIND,
        body=body or partial(run_attempt, database_url=url, storage_root=storage_root),
        policy=replace(PREVIEW_KIND.policy, **policy),
    )
    return KindLoop(engine, kind, exit_process=lambda _code: None)


def preview_job(engine, job_id: UUID | None = None) -> Job:
    """Return the job row of the only preview, or of ``job_id``."""
    with Session(engine) as db:
        statement = select(Job).where(Job.kind == PREVIEW_KIND.name)
        return db.scalars(statement if job_id is None else statement.where(Job.id == job_id)).one()


@pytest.fixture
def previewable(responses):
    client, engine, actor, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=1)
    _activate_plan(engine, catalogue)
    return SimpleNamespace(
        client=client,
        engine=engine,
        actor=actor,
        catalogue=catalogue,
        experiment_id=experiment_id,
        run_id=run_ids[0],
    )


def _post(fixture, run_id=None, spec=None, experiment_id=None):
    return fixture.client.post(
        f"/api/experiments/{experiment_id or fixture.experiment_id}/responses/preview",
        json={
            "run_id": str(run_id or fixture.run_id),
            "spec": spec or _spec(fixture.catalogue),
        },
    )


def _rows(engine, model):
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(model))


def _admit(fixture, count=1, *, age: timedelta | None = None) -> list[UUID]:
    """Admit previews through the real service without the route's bounded wait.

    The route cancels its own request when no loop claims it, and a cancellation is
    final, so a case about what happens to a live preview cannot go through it.
    """

    with Session(fixture.engine) as db:
        jobs = [
            admit_preview(
                db,
                fixture.actor,
                fixture.experiment_id,
                ResponsePreviewRequest(run_id=fixture.run_id, spec=_spec(fixture.catalogue)),
            ).id
            for _ in range(count)
        ]
        if age is not None:
            db.execute(
                text(
                    "UPDATE scientific_preparation_admissions SET"
                    " admitted_at = admitted_at - :age, expires_at = expires_at - :age"
                    " WHERE job_id = ANY(:jobs)"
                ),
                {"age": age, "jobs": jobs},
            )
        db.commit()
    return jobs


@pytest.fixture
def unanswered_budget(monkeypatch) -> int:
    """Shorten the budget a route waits out when no loop ever claims its preview."""
    monkeypatch.setattr(
        service, "_POLICY", replace(FAMILY_POLICIES["preview"], wall_deadline_seconds=1)
    )
    return 1


def _consume(fixture, storage_root, body=None) -> Job:
    """Claim and run one preview exactly as the worker's loop does; return its job row."""
    url = fixture.engine.url.render_as_string(hide_password=False)
    run = body or partial(run_attempt, database_url=url, storage_root=storage_root)
    claimed = []

    def recorded(claim, **bounds):
        claimed.append(claim.job_id)
        return run(claim, **bounds)

    assert preview_loop(fixture.engine, storage_root, recorded).run_once()
    return preview_job(fixture.engine, claimed[0])


def _on_first_poll(monkeypatch, act) -> None:
    """Run ``act`` on the route's first poll, which then reports no outcome.

    What ``act`` does is therefore not charged to the read budget of the poll that reads
    its outcome.
    """
    acted = []

    def poll(db, workspace_id, job_id):
        if acted:
            return service.preview_outcome(db, workspace_id, job_id)
        acted.append(act())
        return None

    monkeypatch.setattr("app.api.endpoints.response_preview.preview_outcome", poll)


def _consume_on_first_poll(
    monkeypatch, fixture, storage_root, *, before=None, then=None, **consume
) -> None:
    """Be the worker on the route's first poll, between the ``before`` and ``then`` hooks."""

    def act():
        if before is not None:
            before()
        _consume(fixture, storage_root, **consume)
        if then is not None:
            then()

    _on_first_poll(monkeypatch, act)


_STORE_PAYLOAD = text(
    "UPDATE response_previews SET payload = cast(:payload AS jsonb), payload_bytes = 30"
    " WHERE id = :id"
)


def publish_undecodable(engine, claim: JobClaim, *, backend_confirmed: bool = True) -> None:
    """End ``claim`` succeeded with a stored payload that is not a preview."""

    def publish(db):
        db.execute(_STORE_PAYLOAD, {"payload": '{"kind": "response_preview"}', "id": claim.job_id})
        return job_queue.finish(db, claim, "succeeded", backend_confirmed=backend_confirmed)

    assert transact(engine, publish) == "succeeded"


def _set_membership(engine, *, active: bool) -> None:
    with Session(engine) as db:
        db.query(WorkspaceMembership).filter(
            WorkspaceMembership.workspace_id == DEVELOPMENT_SANDBOX_ID,
            WorkspaceMembership.user_id == DEVELOPER_USER_ID,
        ).update({"is_active": active})
        db.commit()


@contextmanager
def _holding(engine, statement: str, **parameters):
    """Hold the locks ``statement`` takes in another session until the block exits."""
    with Session(engine) as holder:
        holder.execute(text(statement), parameters)
        try:
            yield holder
        finally:
            holder.commit()


def _only_preview(engine) -> PreviewJob:
    with Session(engine) as db:
        return db.scalars(select(PreviewJob)).one()


HOLD_MEMBERSHIP = (
    "SELECT id FROM workspace_memberships"
    " WHERE workspace_id = :workspace AND user_id = :user FOR UPDATE"
)
MEMBERSHIP = {"workspace": DEVELOPMENT_SANDBOX_ID, "user": DEVELOPER_USER_ID}


def _await_lock_waiter(engine, relation: str, *, timeout: float = 10.0) -> None:
    """Return once another backend is waiting on a lock in a statement naming ``relation``."""
    deadline = monotonic() + timeout
    with engine.connect() as observer:
        while monotonic() < deadline:
            waiting = observer.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'"
                    " AND pid <> pg_backend_pid() AND query LIKE :pattern"
                ),
                {"pattern": f"%{relation}%"},
            ).scalar_one()
            observer.rollback()
            if waiting:
                return
            sleep(0.005)
    raise AssertionError(f"nothing waited on a lock over {relation}")


def _disconnect_when(monkeypatch, *, first=lambda: None) -> None:
    """Report the caller gone on the route's first check, after running ``first``."""

    async def disconnected(_request):
        first()
        return True

    monkeypatch.setattr(Request, "is_disconnected", disconnected)


HOLD_PREVIEW_ROWS = "SELECT id FROM response_previews FOR UPDATE"
HOLD_JOBS = "SELECT id FROM jobs FOR UPDATE"


def _assert_busy(response) -> None:
    assert response.status_code == 503, response.text
    assert response.json() == {"detail": {"code": "preview_busy"}}
    assert response.headers["Retry-After"] == "1"
    assert response.headers["Cache-Control"] == "private, no-store"
