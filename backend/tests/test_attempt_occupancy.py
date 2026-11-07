"""Admission and the watchdog count the same attempts as holding a slot."""

from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.clock import utc_now
from app.models.domain import ResponseJobAttempt, ScientificPreviewAttempt
from app.schemas.response_preview import PreviewClaim, ResponsePreviewRequest
from app.services.response_preview import admit_preview
from app.services.scientific_admission import (
    PREPARATION_CONCURRENT_LIMITS,
    AdmissionRefused,
    admit_preparation,
    expire_preparations,
    occupied_slot_count,
)
from app.workers import response_control, response_watchdog
from app.workers.preview_control import record_preview_child
from app.workers.process_identity import HostIdentity
from app.workers.response_control import finalize_attempt, record_child_identity
from tests.preview_fixtures import _claim_with_backend, _dead_pid
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import HOST, _claim, _queued_jobs, _spec
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

ADMITTED_AGO = timedelta(seconds=1000)
BOOT, INODE = HOST.boot_id, HOST.pid_namespace_inode


def _admit_long_ago(fixture, count: int) -> None:
    with Session(fixture.engine) as db:
        for _ in range(count):
            admit_preview(
                db,
                fixture.actor,
                fixture.experiment_id,
                ResponsePreviewRequest(run_id=fixture.run_id, spec=_spec(fixture.catalogue)),
                now=utc_now() - ADMITTED_AGO,
            )
        db.commit()


def _clear_backend(db) -> None:
    db.execute(
        text(
            "UPDATE scientific_preview_attempts SET backend_pid = NULL, backend_start = NULL,"
            " backend_application_name = NULL"
        )
    )


def _preview_state(db, state: str) -> None:
    if state == "unclaimed":
        return
    _claim_with_backend(db, boot=BOOT, inode=INODE)
    if state in {"child", "child_only"}:
        db.execute(
            text("UPDATE scientific_preview_attempts SET child_pid = :pid, child_start_ticks = 1"),
            {"pid": _dead_pid()},
        )
    if state in {"claimed", "child_only"}:
        _clear_backend(db)


def _children_gone(monkeypatch) -> None:
    monkeypatch.setattr(response_watchdog.ChildHandle, "open", lambda *_: None)


def _principal_is_full(fixture) -> bool:
    with Session(fixture.engine) as db:
        try:
            admit_preparation(
                db,
                workspace_id=fixture.actor.active_workspace.id,
                principal_id=fixture.actor.id,
                ttl_seconds=FAMILY_POLICIES["preview"].wall_deadline_seconds,
            )
        except AdmissionRefused:
            return True
        finally:
            db.rollback()
    return False


@pytest.mark.parametrize(
    "state,occupies",
    [
        ("unclaimed", False),
        ("claimed", False),
        ("backend", True),
        ("child", True),
        ("child_only", True),
    ],
)
def test_the_watchdog_releases_every_preview_admission_counts(
    previewable, monkeypatch, state, occupies
):
    _admit_long_ago(previewable, PREPARATION_CONCURRENT_LIMITS["principal"])
    with Session(previewable.engine) as db:
        _preview_state(db, state)
        db.commit()
    assert _principal_is_full(previewable) is occupies
    _children_gone(monkeypatch)

    response_watchdog.ResponseWatchdog(previewable.engine, host=HOST).run_once()

    assert _principal_is_full(previewable) is False
    with Session(previewable.engine) as db:
        unreleased = db.scalars(
            select(ScientificPreviewAttempt.id).where(
                ScientificPreviewAttempt.released_at.is_(None),
                ScientificPreviewAttempt.claimed_at.is_not(None),
            )
        ).all()
    assert unreleased == []


def _lapsed_response_attempt(responses, monkeypatch):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    claimed_at = utc_now() - ADMITTED_AGO
    monkeypatch.setattr(response_control, "utc_now", lambda: claimed_at)
    with Session(engine) as db:
        claimed = _claim(db)
    monkeypatch.undo()
    return engine, claimed


@pytest.mark.parametrize("state", ["claimed", "child", "finished_unproven"])
def test_the_watchdog_releases_every_response_attempt_admission_counts(
    responses, monkeypatch, state
):
    engine, claimed = _lapsed_response_attempt(responses, monkeypatch)
    with Session(engine) as db:
        if state != "claimed":
            assert record_child_identity(db, claimed, child_pid=_dead_pid(), child_start_ticks=1)
        if state == "finished_unproven":
            finalize_attempt(
                db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=claimed.token,
                code="internal_error", exit_confirmed=False, backend_confirmed=True,
                actor_name="occupancy-test",
            )
            db.commit()
        assert occupied_slot_count(db, claimed.workspace_id) == 1
    monkeypatch.setattr(response_watchdog, "supervisor_alive", lambda *_: False)
    _children_gone(monkeypatch)

    response_watchdog.ResponseWatchdog(engine, host=HOST).run_once()

    with Session(engine) as db:
        assert occupied_slot_count(db, claimed.workspace_id) == 0
        assert db.get_one(ResponseJobAttempt, claimed.attempt_id).released_at is not None


def test_expiry_of_a_claimed_preview_before_its_child_is_recorded_refuses_that_child_go(
    previewable,
):
    _admit_long_ago(previewable, 1)
    with Session(previewable.engine) as db:
        _preview_state(db, "claimed")
        db.commit()
        row = db.scalars(select(ScientificPreviewAttempt)).one()
        claim = PreviewClaim(
            preview_id=row.id,
            admission_id=row.admission_id,
            token=row.token,
            workspace_id=row.workspace_id,
            experiment_id=row.experiment_id,
            run_id=row.run_id,
            deadline_at=row.deadline_at,
        )
        assert expire_preparations(db) == 1
        db.commit()

        assert record_preview_child(db, claim, child_pid=4242, child_start_ticks=7) is False
        assert db.get(ScientificPreviewAttempt, claim.preview_id) is None


def test_a_foreign_watchdog_leaves_a_held_preview_held(previewable):
    _admit_long_ago(previewable, PREPARATION_CONCURRENT_LIMITS["principal"])
    with Session(previewable.engine) as db:
        _preview_state(db, "backend")
        db.commit()

    response_watchdog.ResponseWatchdog(
        previewable.engine, host=HostIdentity(BOOT, INODE + 1, HOST.service_instance_id)
    ).run_once()

    assert _principal_is_full(previewable) is True
