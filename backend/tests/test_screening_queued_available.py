"""A batch that enters the queue becomes available then, so the stuck report waits for it."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES, FamilyPolicy
from app.db import stuck_states
from app.models.domain import ScreeningImportBatch
from app.workers.process_identity import HostIdentity
from app.workers.screening import ScreeningImportWorker
from tests.response_fixtures import database_clock
from tests.screening_fixtures import _commit, screening as screening, single_well_preview

pytestmark = [pytest.mark.core, pytest.mark.integration]

LIVE = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026532001, service_instance_id=uuid4())
POLICY = FAMILY_POLICIES["screening"]
LONG_AGO = timedelta(seconds=POLICY.lease_seconds) + timedelta(hours=1)


def _listed(guarded_database) -> list[dict]:
    report = stuck_states.stuck_states(guarded_database.database_url, LIVE)
    return [row for row in report["rows"] if row["machine"] == "screening_batch"]


def _available_at(engine, batch_id: UUID):
    with Session(engine) as db:
        return db.get_one(ScreeningImportBatch, batch_id).available_at


def _committed_old_preview(screening, backdate_row) -> UUID:
    client, engine, _ = screening
    body = single_well_preview(screening)
    batch_id = UUID(body["batch_id"])
    backdate_row("screening_import_batches", batch_id, LONG_AGO, "created_at", "available_at")
    before = database_clock(engine)
    assert _commit(client, body).status_code == 202
    assert _available_at(engine, batch_id) >= before
    return batch_id


def test_a_preview_committed_long_after_it_was_created_is_not_listed(
    screening, guarded_database, backdate_row
):
    _committed_old_preview(screening, backdate_row)

    assert _listed(guarded_database) == []


def test_a_reaped_batch_is_available_from_its_reaping_and_is_not_listed(
    screening, guarded_database, backdate_row
):
    _, engine, _ = screening
    batch_id = _committed_old_preview(screening, backdate_row)
    with Session(engine) as db:
        lapsed = FamilyPolicy(max_attempts=3, lease_seconds=-3600)
        claimed = ScreeningImportWorker(db, worker_id="lost", policy=lapsed).claim_next()
        assert claimed[0].id == batch_id
    backdate_row("screening_import_batches", batch_id, LONG_AGO, "available_at")

    before = database_clock(engine)
    with Session(engine) as db:
        assert ScreeningImportWorker(db).reap_expired_leases() == 1
    after = database_clock(engine)

    assert before <= _available_at(engine, batch_id) <= after
    assert _listed(guarded_database) == []
