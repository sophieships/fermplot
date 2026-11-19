"""A retry of a committed upload replays its receipt while the retained volume is full (#2346)."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.api.endpoints import upload
from app.core.authorization import active_workspace
from app.models.domain import (
    CommandReceipt,
    ExperimentDesignUnit,
    RetainedStorageCapacity,
    StagedSourceFile,
    WorkspaceMembership,
)
from tests.database_synchronization import wait_for_blocked_session
from tests.planning_fixtures import _destination_fixture, _destination_upload
from tests.planning_fixtures import planning as planning
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    PLAIN_CSV,
    QUEUE_MODELS,
    _plain_upload,
    _reservation_states,
    _row_counts,
    _stage,
    _stored_files,
    _upload_capacity,
)

pytestmark = pytest.mark.integration

ROUTES = ["plain", "destination", "stage"]
KEY = "retried-upload"


@pytest.fixture
def committed(planning, monkeypatch, tmp_path, request):
    """Commit one upload on the route under ``KEY``, then fill the retained volume."""
    client, engine, actor, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    _upload_capacity(engine, tmp_path)
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]

    def send(key, content=PLAIN_CSV):
        if request.param == "plain":
            return _plain_upload(client, headers=keyed({}, key), content=content)
        if request.param == "destination":
            return _destination_upload(
                client, experiment_id, unit_id, key=key, etag=etag, content=content
            )
        return _stage(client, {}, key=key, content=content)

    first = send(KEY)
    assert first.status_code in {201, 202}, first.text
    with Session(engine) as db:
        db.execute(update(RetainedStorageCapacity).values(minimum_free_bytes=2**62))
        db.commit()
    return SimpleNamespace(
        send=send,
        first=first,
        written=lambda: _written(engine, tmp_path),
        engine=engine,
        actor=actor,
        unit_id=unit_id,
    )


def _written(engine, tmp_path):
    return (
        _row_counts(engine, (*QUEUE_MODELS, CommandReceipt, StagedSourceFile)),
        _reservation_states(engine),
        _stored_files(tmp_path),
    )


@pytest.mark.parametrize("committed", ROUTES, indirect=True)
def test_a_retry_replays_its_receipt_without_reserving(committed):
    send, first, written = committed.send, committed.first, committed.written
    before = written()

    retry = send(KEY)

    assert (retry.status_code, retry.headers.get("Command-Replayed")) == (
        first.status_code,
        "true",
    ), retry.text
    assert retry.headers["Command-Receipt-ID"] == first.headers["Command-Receipt-ID"]
    assert retry.json() == first.json()
    assert written() == before


@pytest.mark.parametrize("committed", ROUTES, indirect=True)
def test_a_new_key_or_a_reused_key_is_refused_and_writes_nothing(committed):
    send, written = committed.send, committed.written
    before = written()

    refused = [send(str(uuid4())), send(KEY, PLAIN_CSV + b"2,0.3\n")]

    assert [(row.status_code, row.json()["detail"]["code"]) for row in refused] == [
        (409, "retained_capacity_exhausted")
    ] * 2
    assert written() == before


@pytest.mark.parametrize("committed", ROUTES, indirect=True)
def test_a_retry_waiting_on_a_locked_membership_answers_busy(committed, monkeypatch):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "150")
    actor = committed.actor
    with ThreadPoolExecutor(max_workers=1) as pool, Session(committed.engine) as blocker:
        blocker.scalar(
            select(WorkspaceMembership)
            .filter_by(user_id=actor.id, workspace_id=active_workspace(actor).id)
            .with_for_update()
        )
        retry = pool.submit(committed.send, KEY)
        wait_for_blocked_session(blocker, timeout=3)
        try:
            answer = retry.result(timeout=3)
        finally:
            blocker.rollback()

    assert (answer.status_code, answer.json()["detail"]["code"]) == (409, "command_busy")
    assert answer.headers["Retry-After"] == "1"


@pytest.mark.parametrize("committed", ["destination"], indirect=True)
def test_a_retry_whose_unit_is_removed_before_its_replay_is_not_found(committed, monkeypatch):
    checksum = upload.upload_checksum

    def remove_the_unit(file):
        with Session(committed.engine) as db:
            db.execute(
                delete(ExperimentDesignUnit).where(
                    ExperimentDesignUnit.id == UUID(committed.unit_id)
                )
            )
            db.commit()
        return checksum(file)

    monkeypatch.setattr(upload, "upload_checksum", remove_the_unit)

    retry = committed.send(KEY)

    assert (retry.status_code, retry.headers.get("Command-Replayed")) == (404, None), retry.text
