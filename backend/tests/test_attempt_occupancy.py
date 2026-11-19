"""Preview admission and the preview watchdog count the same previews as holding a slot."""

from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.models.domain import ScientificPreviewAttempt
from app.services.scientific_admission import (
    PREPARATION_CONCURRENT_LIMITS,
    AdmissionRefused,
    admit_preparation,
)
from app.workers.preview_watchdog import PreviewWatchdog
from tests.preview_fixtures import _admit, _claim_with_backend
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import HOST, clock_after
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
    if state == "claimed":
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

    PreviewWatchdog(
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

