"""Scoped commands that lose a lock wait, deadlock or pass their deadline answer 409 command_busy."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import monotonic

import psycopg
import pytest
from fastapi import HTTPException, Request
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.kernel.database_waits import is_bounded_wait_error
from app.kernel.refusals import Refusal
from app.schemas.experiments import ExperimentCreate
from app.services.command_receipts import CommandRequest
from app.services.experiments import create_experiment
from tests.planning_fixtures import _counts, _create
from tests.planning_fixtures import planning as planning

pytestmark = [pytest.mark.core, pytest.mark.integration]

_REQUEST = Request({"type": "http", "headers": [], "client": None})
_BUSY = (409, {"code": "command_busy"}, {"Retry-After": "1"})


def _lock(db, experiment_id):
    db.execute(text("SELECT id FROM experiments WHERE id = :id FOR UPDATE"), {"id": experiment_id})


def _command(db, actor, key, handler):
    command = CommandRequest(
        operation="experiment.create",
        idempotency_key=key,
        path={},
        body=ExperimentCreate(name=key, experiment_type="optimization").model_dump(mode="json"),
    )
    try:
        run_scoped_command(
            _REQUEST,
            db,
            actor,
            command,
            handler=handler,
            check_visibility=lambda: None,
            minimum_role="scientist",
            capability="planning",
        )
    except HTTPException as exc:
        return exc.status_code, exc.detail, exc.headers
    except Refusal as exc:
        return exc.status, exc.detail, exc.headers
    return 201, None, None


def _wait_until(deadline):
    while monotonic() < deadline:
        pass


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

    busy = [key for key, outcome in outcomes.items() if outcome == _BUSY]
    committed = [key for key, outcome in outcomes.items() if outcome == (201, None, None)]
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
    assert outcome == _BUSY
    assert "lock-timeout" not in _receipt_keys(engine)


def test_handler_past_its_deadline_is_busy_and_commits_nothing(planning, monkeypatch):
    _, engine, actor = planning
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "300")
    with Session(engine) as db:

        def checksum_past_the_deadline(context):
            create_experiment(db, context)
            _wait_until(context.deadline)
            raise TransactionBudgetExceeded()

        outcome = _command(db, actor, "deadline-python", checksum_past_the_deadline)
    assert outcome == _BUSY
    assert _counts(engine) == (0, 0, 0, 0)


def test_context_deadline_is_the_budget_deadline(planning, monkeypatch):
    _, engine, actor = planning
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "300")
    with Session(engine) as db:

        def query_at_the_deadline(context):
            create_experiment(db, context)
            _wait_until(context.deadline)
            db.execute(text("SELECT 1"))
            raise AssertionError("the budget let a statement past its deadline")

        late = _command(db, actor, "deadline-late", query_at_the_deadline)
    assert late == _BUSY
    assert _counts(engine) == (0, 0, 0, 0)

    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "5000")
    remaining = []
    with Session(engine) as db:

        def query_well_before_the_deadline(context):
            remaining.append(context.deadline - monotonic())
            db.execute(text("SELECT 1"))
            return create_experiment(db, context)

        early = _command(db, actor, "deadline-early", query_well_before_the_deadline)
    assert remaining[0] >= 0.1
    assert early == (201, None, None)
    assert _counts(engine) == (1, 1, 1, 1)


def test_transaction_budget_yields_its_deadline(guarded_database):
    engine = create_engine(guarded_database.database_url)
    try:
        with engine.connect() as connection:
            with transaction_budget(connection, timeout_ms=300, lock_timeout_ms=100) as deadline:
                assert connection.execute(text("SELECT 1")).scalar_one() == 1
                _wait_until(deadline)
                with pytest.raises(TransactionBudgetExceeded):
                    connection.execute(text("SELECT 1"))
            connection.rollback()
    finally:
        engine.dispose()


@pytest.fixture
def budget_connection(guarded_database):
    engine = create_engine(guarded_database.database_url)
    try:
        with engine.connect() as connection:
            yield connection
            connection.rollback()
    finally:
        engine.dispose()


@pytest.fixture
def budget_clock(monkeypatch):
    spent = [0.0]
    monkeypatch.setattr("app.db.transaction_budget.monotonic", lambda: monotonic() + spent[0])
    return spent


def _sleep_is_cut_at_the_deadline(connection):
    started = monotonic()
    with pytest.raises(OperationalError) as refused:
        connection.execute(text("SELECT pg_sleep(5)"))
    assert is_bounded_wait_error(refused.value)
    assert monotonic() - started < 2


@pytest.mark.parametrize(("max_overrun_ms", "expected"), [(1_000, 11), (0, 21)])
def test_the_limits_are_sent_again_only_past_the_allowed_overrun(
    budget_connection, budget_clock, monkeypatch, max_overrun_ms, expected
):
    round_trips = []
    execute = psycopg.Cursor.execute

    def counted(cursor, *args, **kwargs):
        round_trips.append(cursor)
        return execute(cursor, *args, **kwargs)

    monkeypatch.setattr(psycopg.Cursor, "execute", counted)
    monkeypatch.setattr("app.db.transaction_budget.monotonic", lambda: budget_clock[0])
    with transaction_budget(
        budget_connection,
        timeout_ms=15_000,
        lock_timeout_ms=5_000,
        max_overrun_ms=max_overrun_ms,
    ):
        for _ in range(10):
            assert budget_connection.execute(text("SELECT 1")).scalar_one() == 1
            budget_clock[0] += 0.1
        budget_connection.commit()
    assert len(round_trips) == expected


def test_a_statement_late_in_the_budget_ends_at_the_deadline(budget_connection, budget_clock):
    with transaction_budget(budget_connection, timeout_ms=15_000, lock_timeout_ms=5_000):
        budget_connection.execute(text("SELECT 1"))
        budget_clock[0] = 14.7
        _sleep_is_cut_at_the_deadline(budget_connection)


def test_a_rolled_back_savepoint_keeps_the_deadline(budget_connection, budget_clock):
    with transaction_budget(budget_connection, timeout_ms=15_000, lock_timeout_ms=5_000):
        savepoint = budget_connection.begin_nested()
        budget_clock[0] = 14.7
        budget_connection.execute(text("SELECT 1"))
        savepoint.rollback()
        _sleep_is_cut_at_the_deadline(budget_connection)


@pytest.mark.parametrize("end", ["commit", "rollback"])
def test_the_next_transaction_under_one_budget_keeps_the_deadline(budget_connection, end):
    with transaction_budget(budget_connection, timeout_ms=1_000, lock_timeout_ms=500):
        budget_connection.execute(text("SELECT 1"))
        getattr(budget_connection, end)()
        _sleep_is_cut_at_the_deadline(budget_connection)
