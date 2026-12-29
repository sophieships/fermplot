"""Each declared status machine is what the database and the ORM enforce."""

import importlib
import pkgutil
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import permutations
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import DateTime, bindparam, func, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app
import app.models
from app.core.experiment_status import EXPERIMENT_STATUS
from app.core.ingestion_status import INGESTION_JOB, UPLOADED_FILE
from app.core.job_status import JOB, JOB_TERMINAL
from app.core.run_status import RUN_STATUS
from app.core.state_machine import MoveRefused, StateMachine, guarded_columns
from app.db.database import engine
from app.models.domain import Workspace

pytestmark = pytest.mark.core

_NOW = datetime(2026, 1, 1, tzinfo=UTC)
GUARDED = guarded_columns()
each_machine = pytest.mark.parametrize("guarded", GUARDED, ids=lambda guarded: guarded.machine.name)


def _modules(package):
    for info in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
        yield importlib.import_module(info.name)


def test_every_declared_machine_guards_a_column_this_test_collected():
    declared = {
        value.name
        for module in _modules(app)
        for value in vars(module).values()
        if isinstance(value, StateMachine)
    }
    list(_modules(app.models))

    collected = [guarded.machine.name for guarded in GUARDED]
    assert [guarded.machine.name for guarded in guarded_columns()] == collected
    assert set(collected) == declared


def _upload(connection, workspace_id, status: str):
    return connection.execute(
        text(
            "INSERT INTO uploaded_files (workspace_id, filename, file_size, status) "
            "VALUES (:workspace_id, 'machine.csv', 1, :status) RETURNING id"
        ),
        {"workspace_id": workspace_id, "status": status},
    ).scalar_one()


def _run(connection, workspace_id, status: str):
    return connection.execute(
        text(
            "INSERT INTO runs (workspace_id, name, status) "
            "VALUES (:workspace_id, 'machine probe', :status) RETURNING id"
        ),
        {"workspace_id": workspace_id, "status": status},
    ).scalar_one()


def _job(connection, workspace_id, status: str):
    run_id = _run(connection, workspace_id, "draft")
    source_id = connection.execute(
        text(
            "INSERT INTO data_sources (workspace_id, run_id, source_type, source_name) "
            "VALUES (:workspace_id, :run_id, 'csv', 'machine.csv') RETURNING id"
        ),
        {"workspace_id": workspace_id, "run_id": run_id},
    ).scalar_one()
    return connection.execute(
        text(
            "INSERT INTO ingestion_jobs (data_source_id, status, completed_at) "
            "VALUES (:source_id, :status, now()) RETURNING id"
        ),
        {"source_id": source_id, "status": status},
    ).scalar_one()


def _experiment(connection, workspace_id, status: str):
    return connection.execute(
        text(
            "INSERT INTO experiments (workspace_id, name, status) "
            "VALUES (:workspace_id, 'machine probe', :status) RETURNING id"
        ),
        {"workspace_id": workspace_id, "status": status},
    ).scalar_one()


def _queue_job(connection, workspace_id, state: str):
    running = state == "running"
    return connection.execute(
        text(
            "INSERT INTO jobs (workspace_id, kind, state, max_attempts, attempt_count, "
            "lease_token, lease_owner, claimed_at, lease_expires_at, finished_at, "
            "error_code, cancel_requested_at, principal_id, principal_type, actor_name, "
            "credential_kind) VALUES (:workspace_id, 'probe', :state, 3, :attempts, "
            ":token, :owner, :claimed, :claimed + interval '1 minute', :finished, "
            ":error, :finished, :principal, 'user', 'Machine', 'development') RETURNING id"
        ).bindparams(bindparam("claimed", type_=DateTime(timezone=True))),
        {
            "workspace_id": workspace_id,
            "state": state,
            "attempts": 0 if state == "queued" else 1,
            "token": uuid4() if running else None,
            "owner": "machine" if running else None,
            "claimed": _NOW if running else None,
            "finished": _NOW if JOB_TERMINAL.holds(state) else None,
            "error": "probe_failed" if state == "failed" else None,
            "principal": uuid4(),
        },
    ).scalar_one()


INSERTS = {
    JOB.name: _queue_job,
    RUN_STATUS.name: _run,
    INGESTION_JOB.name: _job,
    UPLOADED_FILE.name: _upload,
    EXPERIMENT_STATUS.name: _experiment,
}


CHOSEN = {
    "archived_from_status": "completed",
    "completed_at": func.now(),
    "started_at": func.now(),
    "lease_token": uuid4(),
    "lease_owner": "machine",
    "claimed_at": func.now(),
    "lease_expires_at": func.now() + timedelta(minutes=1),
    "run_after": func.now(),
    "error_code": "probe_failed",
}


def _job_refusal(row_id, source: str, target: str) -> str:
    if JOB_TERMINAL.holds(source):
        return f"job {row_id} is terminal"
    return f"job {row_id} cannot move from {source} to {target}"


def _refusal(noun: str):
    return lambda row_id, source, target: f"{noun} {row_id} cannot move from {source} to {target}"


REFUSALS = {
    RUN_STATUS.name: _refusal("run"),
    INGESTION_JOB.name: _refusal("ingestion job"),
    UPLOADED_FILE.name: _refusal("uploaded file"),
    EXPERIMENT_STATUS.name: _refusal("experiment"),
    JOB.name: _job_refusal,
}


class _Probe:
    """Insert a row of one machine and name the columns a move into a state also writes."""

    def __init__(self, guarded, connection, workspace_id) -> None:
        self.machine = guarded.machine
        self.model = guarded.column.class_
        self.column = guarded.column.key
        self.connection = connection
        self._workspace_id = workspace_id

    def moves(self):
        """Yield every ordered pair of distinct states, each undone before the next."""
        for source, target in permutations(sorted(self.machine.states), 2):
            with _undone(self.connection):
                yield source, target

    def insert(self, state: str):
        row_id = INSERTS[self.machine.name](self.connection, self._workspace_id, state)
        self.check_deferred()
        return row_id

    def check_deferred(self) -> None:
        """Run the deferred constraints a commit would run; a savepoint release skips them."""
        self.connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        self.connection.execute(text("SET CONSTRAINTS ALL DEFERRED"))

    def companions(self, source: str, target: str) -> dict:
        """Return what the declared move, or any declared move into ``target``, also writes.

        An unlisted move carries the columns a listed move into the same state needs, so
        the database refuses it for the pair alone.
        """
        move = self.machine.move(source, target) or next(
            (move for move in self.machine.moves if move.target == target), None
        )
        computed = (
            {name: compute(self.model) for name, compute in move.sets.items()} if move else {}
        )
        computed |= {name: CHOSEN[name] for name in move.chosen} if move else {}
        return computed

    def refusal(self, row_id, source: str, target: str) -> str:
        """Return the message the machine's guard trigger raises for an unlisted move."""
        return REFUSALS[self.machine.name](row_id, source, target)

    def stored(self, row_id) -> str:
        return self.connection.execute(
            text(f"SELECT {self.column} FROM {self.model.__tablename__} WHERE id = :id"),
            {"id": row_id},
        ).scalar_one()


@contextmanager
def _undone(connection):
    savepoint = connection.begin_nested()
    try:
        yield
    finally:
        savepoint.rollback()


@pytest.fixture
def probe(requires_postgres, guarded):
    with engine.connect() as connection, connection.begin() as transaction:
        with Session(connection) as db:
            workspace = Workspace(id=uuid4(), slug=f"machine-{uuid4().hex[:8]}", name="Machine")
            db.add(workspace)
            db.flush()
            workspace_id = workspace.id
        yield _Probe(guarded, connection, workspace_id)
        transaction.rollback()


@each_machine
@pytest.mark.integration
def test_the_database_commits_listed_moves_and_its_guard_refuses_the_rest(probe, subtests):
    model = probe.model
    for source, target in probe.moves():
        with subtests.test(source=source, target=target):
            row_id = probe.insert(source)
            move = (
                update(model)
                .where(model.id == row_id)
                .values({probe.column: target, **probe.companions(source, target)})
            )
            listed = probe.machine.move(source, target) is not None
            if listed:
                probe.connection.execute(move)
                probe.check_deferred()
            else:
                with pytest.raises(IntegrityError) as refused, probe.connection.begin_nested():
                    probe.connection.execute(move)
                driver_error = refused.value.orig
                assert isinstance(driver_error, psycopg.Error)
                assert driver_error.diag.message_primary == probe.refusal(row_id, source, target)

            assert probe.stored(row_id) == (target if listed else source)


@each_machine
@pytest.mark.integration
def test_an_update_that_keeps_the_status_passes_the_guard(probe):
    source = probe.machine.moves[0].source
    row_id = probe.insert(source)
    probe.connection.execute(
        update(probe.model).where(probe.model.id == row_id).values({probe.column: source})
    )
    probe.check_deferred()

    assert probe.stored(row_id) == source


@each_machine
@pytest.mark.integration
def test_an_orm_write_of_an_unlisted_move_is_refused_before_flush(probe, subtests):
    for source, target in probe.moves():
        with subtests.test(source=source, target=target):
            row_id = probe.insert(source)
            with Session(probe.connection, join_transaction_mode="create_savepoint") as db:
                row = db.get(probe.model, row_id)
                if probe.machine.move(source, target) is not None:
                    setattr(row, probe.column, target)
                    for name, value in probe.companions(source, target).items():
                        setattr(row, name, value)
                    db.commit()
                    probe.check_deferred()
                    assert probe.stored(row_id) == target
                else:
                    with pytest.raises(MoveRefused):
                        setattr(row, probe.column, target)
                    assert getattr(row, probe.column) == source
