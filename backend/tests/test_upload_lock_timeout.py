"""A plain upload that waits past its lock or budget answers command_busy and commits nothing."""

from time import sleep

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import upload_files
from app.models.domain import CommandReceipt
from tests.planning_fixtures import planning as planning
from tests.upload_fixtures import (
    QUEUE_MODELS,
    _new_run,
    _plain_upload,
    _row_counts,
    _stored_files,
)
from tests.upload_fixtures import (
    uploads as uploads,
)

pytestmark = pytest.mark.integration


def _hold_run(engine, run_id) -> Session:
    blocker = Session(engine)
    blocker.execute(text("SELECT 1 FROM runs WHERE id = :id FOR UPDATE"), {"id": run_id})
    return blocker


def _assert_busy_and_unchanged(response, engine, tmp_path, before, files):
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "command_busy"
    assert response.headers["Retry-After"] == "1"
    assert _row_counts(engine, QUEUE_MODELS + (CommandReceipt,)) == before
    assert _stored_files(tmp_path) == files


def test_upload_waiting_past_the_lock_timeout_is_busy_and_commits_nothing(
    uploads, monkeypatch, tmp_path
):
    client, engine, _ = uploads
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    run_id = _new_run(engine)
    before = _row_counts(engine, QUEUE_MODELS + (CommandReceipt,))
    blocker = _hold_run(engine, run_id)
    try:
        response = _plain_upload(client, run_id=run_id)
    finally:
        blocker.rollback()
        blocker.close()

    _assert_busy_and_unchanged(response, engine, tmp_path, before, [])
    retry = _plain_upload(client, run_id=run_id)
    assert retry.status_code == 202, retry.text


def test_duplicate_upload_against_a_locked_run(uploads, monkeypatch, tmp_path):
    client, engine, _ = uploads
    run_id = _new_run(engine)
    first = _plain_upload(client, run_id=run_id)
    assert first.status_code == 202, first.text
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    before = _row_counts(engine, QUEUE_MODELS + (CommandReceipt,))
    files = _stored_files(tmp_path)
    blocker = _hold_run(engine, run_id)
    try:
        response = _plain_upload(client, run_id=run_id)
    finally:
        blocker.rollback()
        blocker.close()

    _assert_busy_and_unchanged(response, engine, tmp_path, before, files)


def test_upload_exhausting_its_budget_before_queueing_is_busy(uploads, monkeypatch, tmp_path):
    client, engine, _ = uploads
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "1000")
    fsync_directory = upload_files.fsync_directory

    def slow_fsync(path):
        fsync_directory(path)
        sleep(1.2)

    monkeypatch.setattr(upload_files, "fsync_directory", slow_fsync)
    before = _row_counts(engine, QUEUE_MODELS + (CommandReceipt,))

    response = _plain_upload(client)

    _assert_busy_and_unchanged(response, engine, tmp_path, before, [])
