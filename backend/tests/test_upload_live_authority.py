"""Uploads re-check live workspace authority before they commit."""

from sqlalchemy.orm import Session
import pytest

from app.api import upload_files
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID, membership_id
from app.models.domain import AuditLog, CommandReceipt, WorkspaceMembership

from tests.planning_fixtures import _destination_fixture, _destination_upload
from tests.planning_fixtures import planning as planning
from tests.upload_fixtures import (
    QUEUE_MODELS,
    _finish_job,
    _new_run,
    _plain_upload,
    _reservation_states,
    _row_counts,
    _stored_files,
    _upload_capacity,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]


def _finished_upload(client, engine, run_id):
    first = _plain_upload(client, run_id=run_id)
    assert first.status_code == 202, first.text
    _finish_job(engine, first.json()["job_id"])


def _revoke_after_streaming(monkeypatch, engine):
    stream = upload_files.stream_upload_to_disk

    def stream_then_revoke(*args, **kwargs):
        checksum = stream(*args, **kwargs)
        with Session(engine) as db:
            membership = db.get(
                WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
            )
            membership.is_active = False
            db.commit()
        return checksum

    monkeypatch.setattr(upload_files, "stream_upload_to_disk", stream_then_revoke)


def _committed(engine):
    with Session(engine) as db:
        return (
            _row_counts(engine, QUEUE_MODELS + (CommandReceipt,)),
            db.query(AuditLog).count(),
        )


@pytest.mark.parametrize("route", ["new", "attach", "duplicate", "forced", "destination"])
def test_upload_is_refused_when_membership_is_removed_before_commit(
    planning, monkeypatch, tmp_path, route
):
    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    _upload_capacity(engine, tmp_path)
    run_id = _new_run(engine) if route != "new" else None
    if route in {"duplicate", "forced"}:
        _finished_upload(client, engine, run_id)
    files = _stored_files(tmp_path)
    reservations = _reservation_states(engine)
    before = _committed(engine)
    _revoke_after_streaming(monkeypatch, engine)

    if route == "destination":
        response = _destination_upload(client, experiment_id, unit_id)
    elif route == "new":
        response = _plain_upload(client)
    else:
        response = _plain_upload(client, run_id=run_id, force_reprocess=route == "forced")

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
    assert _committed(engine) == before
    assert _stored_files(tmp_path) == files
    assert _reservation_states(engine) == [*reservations, "abandoned"]
