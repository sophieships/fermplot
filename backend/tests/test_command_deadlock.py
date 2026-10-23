"""Scoped commands that lose a lock wait or a deadlock answer 409 command_busy."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi import HTTPException, Request
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
import pytest

from app.api.command_routes import run_scoped_command
from app.kernel.refusals import Refusal
from app.schemas.experiments import ExperimentCreate
from app.services.command_receipts import CommandRequest
from app.services.experiments import create_experiment

from tests.planning_fixtures import planning as planning, _create

pytestmark = [pytest.mark.core, pytest.mark.integration]

_REQUEST = Request({"type": "http", "headers": [], "client": None})


def _lock(db, experiment_id):
    db.execute(
        text("SELECT id FROM experiments WHERE id = :id FOR UPDATE"), {"id": experiment_id}
    )


def _command(db, actor, key, handler):
    command = CommandRequest(
        operation="experiment.create",
        idempotency_key=key,
        path={},
        body=ExperimentCreate(name=key, experiment_type="optimization").model_dump(mode="json"),
    )
    try:
        run_scoped_command(
            _REQUEST, db, actor, command,
            handler=handler,
            check_visibility=lambda: None,
            minimum_role="scientist",
            capability="planning",
        )
    except HTTPException as exc:
        return exc.status_code, exc.detail
    except Refusal as exc:
        return exc.status, exc.detail
    return 201, None


def _receipt_keys(engine):
    with Session(engine) as db:
        return set(db.scalars(text("SELECT idempotency_key FROM command_receipts")))


def _two_experiments(client):
    return tuple(
        _create(client, key=f"deadlock-seed-{index}").json()["result"]["id"] for index in (1, 2)
    )


def test_deadlock_victim_answers_command_busy_and_the_other_commits(planning, monkeypatch):
    client, engine, actor = planning
    first, second = _two_experiments(client)
    # Only deadlock detection may pick the victim; a lock or statement timeout also answers 409.
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "60000")
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "60000")
    both_hold_one = Barrier(2, timeout=10)

    def run(key, order):
        def handler(context):
            _lock(db, order[0])
            both_hold_one.wait()
            _lock(db, order[1])
            return create_experiment(db, context)

        with Session(engine) as db:
            return _command(db, actor, key, handler)

    with ThreadPoolExecutor(max_workers=2) as pool:
        forward = pool.submit(run, "deadlock-forward", (first, second))
        backward = pool.submit(run, "deadlock-backward", (second, first))
        outcomes = {"deadlock-forward": forward.result(), "deadlock-backward": backward.result()}

    busy = [key for key, outcome in outcomes.items() if outcome == (409, {"code": "command_busy"})]
    committed = [key for key, outcome in outcomes.items() if outcome == (201, None)]
    assert len(busy) == 1, outcomes
    assert len(committed) == 1, outcomes
    keys = _receipt_keys(engine)
    assert busy[0] not in keys
    assert committed[0] in keys


def test_lock_timeout_answers_command_busy_without_a_receipt(
    planning, guarded_database, monkeypatch
):
    client, engine, actor = planning
    first, _ = _two_experiments(client)
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "150")
    blocker_engine = create_engine(guarded_database.migration_database_url)
    try:
        with blocker_engine.connect() as blocker, Session(engine) as db:
            _lock(blocker, first)

            def handler(context):
                _lock(db, first)
                return create_experiment(db, context)

            outcome = _command(db, actor, "lock-timeout", handler)
            blocker.rollback()
    finally:
        blocker_engine.dispose()
    assert outcome == (409, {"code": "command_busy"})
    assert "lock-timeout" not in _receipt_keys(engine)
