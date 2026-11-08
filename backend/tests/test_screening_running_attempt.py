"""A running screening batch always holds an open attempt for its current admission."""

from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.attempt_policies import FamilyPolicy
from app.db import stuck_states
from app.workers import screening as screening_worker
from app.workers.process_identity import HostIdentity
from app.workers.screening import ScreeningImportWorker
from tests.screening_fixtures import _commit, screening as screening, single_well_preview
from tests.test_set_based_inputs_migration import _refusal as refusal

pytestmark = [pytest.mark.core, pytest.mark.integration]

LIVE = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026532001, service_instance_id=uuid4())
LAPSED = FamilyPolicy(max_attempts=3, lease_seconds=-3600)
RELEASE = (
    "UPDATE screening_import_attempts SET released_at = clock_timestamp(),"
    " outcome = 'reclaimed' WHERE batch_id = :id"
)
ORPHANING = [
    (True, RELEASE),
    (True, "DELETE FROM screening_import_attempts WHERE batch_id = :id"),
    (True, "UPDATE screening_import_attempts SET receipt_id = uuid_generate_v4() WHERE batch_id = :id"),
    (False, "UPDATE screening_import_batches SET state = 'running' WHERE id = :id"),
]


def admitted(screening, *, claim: bool) -> UUID:
    """Admit one single-well batch and, when asked, claim it under a lease that has lapsed."""
    client, engine, _ = screening
    body = single_well_preview(screening)
    assert _commit(client, body).status_code == 202
    if claim:
        with Session(engine) as db:
            ScreeningImportWorker(db, worker_id="lost", policy=LAPSED).claim_next()
    return UUID(body["batch_id"])


def _state(engine, batch_id: UUID) -> str:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT state FROM screening_import_batches WHERE id = :id"), {"id": batch_id}
        ).scalar_one()


def _owner_absent(guarded_database) -> list[str]:
    report = stuck_states.stuck_states(guarded_database.database_url, LIVE)
    return [
        row["batch_id"]
        for row in report["rows"]
        if row["machine"] == "screening_batch" and row["stuck"] == "owner_absent"
    ]


def _reap(engine) -> int:
    with Session(engine) as db:
        return ScreeningImportWorker(db).reap_expired_leases()


def _held_then_reaped(engine, guarded_database, batch_id: UUID) -> None:
    assert _state(engine, batch_id) == "running"
    assert _owner_absent(guarded_database) == []
    assert _reap(engine) == 1
    assert _state(engine, batch_id) == "queued"


def test_a_worker_lost_after_its_claim_leaves_an_open_attempt_the_reaper_takes_back(
    screening, guarded_database
):
    _, engine, _ = screening
    batch_id = admitted(screening, claim=True)

    _held_then_reaped(engine, guarded_database, batch_id)


def test_a_publication_that_raises_requeues_the_batch_with_its_attempt_released(
    screening, guarded_database, monkeypatch
):
    _, engine, _ = screening
    batch_id = admitted(screening, claim=False)
    monkeypatch.setattr(screening_worker, "publish_batch", Mock(side_effect=RuntimeError("boom")))

    with Session(engine) as db, pytest.raises(RuntimeError):
        ScreeningImportWorker(db).run_once()

    assert _state(engine, batch_id) == "queued"
    assert _owner_absent(guarded_database) == []


def test_a_batch_move_that_fails_after_the_release_keeps_the_attempt_open(
    screening, guarded_database, monkeypatch
):
    _, engine, _ = screening
    batch_id = admitted(screening, claim=True)

    with monkeypatch.context() as patch:
        patch.setattr(screening_worker, "decide", Mock(side_effect=RuntimeError("boom")))
        with pytest.raises(RuntimeError):
            _reap(engine)

    _held_then_reaped(engine, guarded_database, batch_id)


@pytest.mark.parametrize("claim, statement", ORPHANING)
def test_a_running_batch_without_an_open_attempt_is_refused_and_listed_when_stored(
    screening, guarded_database, claim, statement
):
    _, engine, _ = screening
    batch_id = admitted(screening, claim=claim)

    assert refusal(engine, statement, {"id": batch_id}) == (
        "23514",
        f"running screening import batch {batch_id} has no open attempt",
    )
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with owner.begin() as connection:
            for table in ("screening_import_attempts", "screening_import_batches"):
                connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
            connection.execute(text(statement), {"id": batch_id})
            for table in ("screening_import_attempts", "screening_import_batches"):
                connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
    finally:
        owner.dispose()

    assert _state(engine, batch_id) == "running"
    assert _owner_absent(guarded_database) == [str(batch_id)]
