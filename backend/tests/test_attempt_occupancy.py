"""Admission and the watchdog count the same attempts as holding a slot."""

from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.models.domain import ResponseJobAttempt, ScientificPreviewAttempt
from app.services.scientific_admission import (
    PREPARATION_CONCURRENT_LIMITS,
    AdmissionRefused,
    admit_preparation,
    occupied_slot_count,
)
from app.workers import response_watchdog
from app.workers.response_control import finalize_attempt
from tests.preview_fixtures import _admit, _claim_with_backend, _dead_pid
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import HOST, claimed_job, clock_after
from tests.response_fixtures import backdate_attempt as backdate_attempt
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

ADMITTED_AGO = timedelta(seconds=1000)
BOOT, INODE = HOST.boot_id, HOST.pid_namespace_inode


def _admit_long_ago(fixture, count: int) -> None:
    _admit(fixture, count, age=ADMITTED_AGO)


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
    previewable, state, occupies
):
    _admit_long_ago(previewable, PREPARATION_CONCURRENT_LIMITS["principal"])
    with Session(previewable.engine) as db:
        _preview_state(db, state)
        db.commit()
    assert _principal_is_full(previewable) is occupies

    response_watchdog.ResponseWatchdog(
        previewable.engine, now=clock_after(ADMITTED_AGO.total_seconds())
    ).run_once()

    assert _principal_is_full(previewable) is False
    with Session(previewable.engine) as db:
        unreleased = db.scalars(
            select(ScientificPreviewAttempt.id).where(
                ScientificPreviewAttempt.released_at.is_(None),
                ScientificPreviewAttempt.claimed_at.is_not(None),
            )
        ).all()
    assert unreleased == []


def _lapsed_response_attempt(responses, backdate_attempt):
    engine, claimed = claimed_job(responses)
    backdate_attempt(ResponseJobAttempt, claimed.attempt_id, ADMITTED_AGO)
    return engine, claimed


@pytest.mark.parametrize("state", ["claimed", "finished_unproven"])
def test_the_watchdog_releases_every_response_attempt_admission_counts(
    responses, backdate_attempt, state
):
    engine, claimed = _lapsed_response_attempt(responses, backdate_attempt)
    with Session(engine) as db:
        if state == "finished_unproven":
            finalize_attempt(
                db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=claimed.token,
                code="internal_error", exit_confirmed=False, backend_confirmed=True,
                actor_name="occupancy-test",
            )
            db.commit()
        assert occupied_slot_count(db, claimed.workspace_id) == 1
    response_watchdog.ResponseWatchdog(engine).run_once()

    with Session(engine) as db:
        assert occupied_slot_count(db, claimed.workspace_id) == 0
        assert db.get_one(ResponseJobAttempt, claimed.attempt_id).released_at is not None
