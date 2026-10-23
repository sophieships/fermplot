"""Command handlers read the budget deadline from their context and stop when it passes."""

from time import monotonic

from fastapi import HTTPException, Request
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
import pytest

from app.api.command_routes import command_errors, run_scoped_command
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.schemas.experiments import ExperimentCreate
from app.services.command_receipts import CommandRequest
from app.services.experiments import create_experiment

from tests.planning_fixtures import planning as planning, _counts

pytestmark = [pytest.mark.core, pytest.mark.integration]

_REQUEST = Request({"type": "http", "headers": [], "client": None})


def _wait_until(deadline):
    while monotonic() < deadline:
        pass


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
            errors=command_errors,
        )
    except HTTPException as exc:
        return exc.status_code, exc.detail, exc.headers
    return 201, None, None


def test_handler_past_its_deadline_is_busy_and_commits_nothing(planning, monkeypatch):
    _, engine, actor = planning
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "300")
    with Session(engine) as db:

        def checksum_past_the_deadline(context):
            create_experiment(db, context)
            _wait_until(context.deadline)
            raise TransactionBudgetExceeded()

        outcome = _command(db, actor, "deadline-python", checksum_past_the_deadline)
    assert outcome == (409, {"code": "command_busy"}, {"Retry-After": "1"})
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
    assert late == (409, {"code": "command_busy"}, {"Retry-After": "1"})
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
