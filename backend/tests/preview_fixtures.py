"""Shared admission, claim and request helpers for the contained preview suites.

The containment module cannot reach fixtures defined inside another test module, so the
preview fixture and the helpers that stand in for a consumer live here and are imported
by every suite that drives a preview.
"""

import os
import subprocess
import sys
import threading
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.core.attempt_policies import FAMILY_POLICIES
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import ScientificPreviewAttempt, WorkspaceMembership
from app.schemas.response_preview import PreviewClaim, ResponsePreviewRequest
from app.services import response_preview as service
from app.services.response_preview import admit_preview
from app.workers.preview_child import run_preview
from app.workers.preview_control import claim_next_preview, finalize_preview
from app.workers.process_identity import HostIdentity, process_start_ticks

from tests.response_fixtures import _activate_plan, _experiment_with_runs, _spec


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


def _dead_pid() -> int:
    """Return a PID that has certainly exited, by starting and reaping a process."""
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait(timeout=30)
    return process.pid


def _claim_with_backend(db, *, limit=None, boot=None, inode=1, supervisor_pid=None) -> None:
    """Record the claim and backend identity a real consumer writes before it reads."""
    pid = supervisor_pid or _dead_pid()
    # A live supervisor must carry its real start ticks; a mismatch is exactly what proves
    # a PID was recycled, so inventing one would make every live owner look dead.
    ticks = (process_start_ticks(pid) or 0) if supervisor_pid else 1
    rows = db.scalars(
        select(ScientificPreviewAttempt.id).order_by(ScientificPreviewAttempt.created_at)
    ).all()
    for identity in rows[:limit]:
        db.execute(
            text(
                "UPDATE scientific_preview_attempts SET claimed_at = now(),"
                " service_instance_id = :instance, host_boot_id = :boot,"
                " pid_namespace_inode = :inode, supervisor_pid = :pid,"
                " supervisor_start_ticks = :ticks,"
                " backend_pid = :pid, backend_start = now(),"
                " backend_application_name = 'fermplot-response-preview:test'"
                " WHERE id = :id"
            ),
            {
                "instance": uuid4(),
                "boot": boot or uuid4(),
                "inode": inode,
                "pid": pid,
                "ticks": ticks,
                "id": identity,
            },
        )
    db.flush()


def _claim_with_child(db, *, limit=None, child_pid=None) -> None:
    _claim_with_backend(db, limit=limit)
    rows = db.scalars(
        select(ScientificPreviewAttempt.id).order_by(ScientificPreviewAttempt.created_at)
    ).all()
    for identity in rows[:limit]:
        db.execute(
            text(
                "UPDATE scientific_preview_attempts SET child_pid = :pid, child_start_ticks = 1"
                " WHERE id = :id"
            ),
            {"pid": child_pid or _dead_pid(), "id": identity},
        )
    db.flush()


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


def _admit(fixture, count=1, *, age: timedelta | None = None) -> None:
    """Admit previews through the real service without the route's bounded wait.

    The route cancels its own request when no consumer claims it, and a cancellation is
    immutable, so a case about what happens to a live preview cannot go through it.
    """

    with Session(fixture.engine) as db:
        admissions = [
            admit_preview(
                db,
                fixture.actor,
                fixture.experiment_id,
                ResponsePreviewRequest(run_id=fixture.run_id, spec=_spec(fixture.catalogue)),
            ).admission_id
            for _ in range(count)
        ]
        if age is not None:
            _backdate_admissions(db, age, admissions)
        db.commit()


def _claim_of(row: ScientificPreviewAttempt) -> PreviewClaim:
    return PreviewClaim(
        preview_id=row.id,
        admission_id=row.admission_id,
        token=row.token,
        workspace_id=row.workspace_id,
        experiment_id=row.experiment_id,
        run_id=row.run_id,
        deadline_at=row.deadline_at,
    )


@pytest.fixture
def unanswered_budget(monkeypatch) -> int:
    """Shorten the budget a route waits out when no consumer ever claims its preview."""
    monkeypatch.setattr(
        service, "_POLICY", replace(FAMILY_POLICIES["preview"], wall_deadline_seconds=1)
    )
    return 1


def _consume(fixture, storage_root, *, exit_confirmed=True):
    """Claim, evaluate and finalise one preview exactly as the real consumer does."""

    url = str(fixture.engine.url.render_as_string(hide_password=False))
    with Session(fixture.engine) as db:
        claim = claim_next_preview(
            db,
            host=HostIdentity(uuid4(), 4026531836, uuid4()),
            supervisor_pid=os.getpid(),
            supervisor_start_ticks=0,
        )
    assert claim is not None
    report = run_preview(
        claim,
        database_url=url,
        storage_root=storage_root,
        stop=threading.Event(),
        deadline_monotonic=monotonic() + FAMILY_POLICIES["preview"].wall_deadline_seconds,
    )
    prepared = report.outcome == "prepared"
    with Session(fixture.engine) as db:
        finalize_preview(
            db,
            preview_id=claim.preview_id,
            token=claim.token,
            code="prepared" if prepared else report.code,
            payload=report.preview if prepared else None,
            exit_confirmed=exit_confirmed,
            backend_confirmed=True,
        )
        db.commit()
    return claim, report


def _consume_on_first_poll(
    monkeypatch, fixture, storage_root, *, before=None, then=None, **consume
) -> None:
    """Be the consumer on the route's first poll, between the ``before`` and ``then`` hooks.

    That poll reports no outcome, so the consumer's run is not charged to the read budget
    of the poll that reads it.
    """
    consumed = []

    def poll(db, preview_id, token):
        if consumed:
            return service.preview_terminal_reason(db, preview_id, token)
        if before is not None:
            before()
        consumed.append(_consume(fixture, storage_root, **consume))
        if then is not None:
            then()
        return None

    monkeypatch.setattr("app.api.endpoints.response_preview.preview_terminal_reason", poll)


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


def _only_preview(engine) -> ScientificPreviewAttempt:
    with Session(engine) as db:
        return db.scalars(select(ScientificPreviewAttempt)).one()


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


HOLD_PREVIEW_ROWS = "SELECT id FROM scientific_preview_attempts FOR UPDATE"


def _assert_busy(response) -> None:
    assert response.status_code == 503, response.text
    assert response.json() == {"detail": {"code": "preview_busy"}}
    assert response.headers["Retry-After"] == "1"
    assert response.headers["Cache-Control"] == "private, no-store"
