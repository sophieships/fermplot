"""Each declared status machine is what the database and the ORM enforce."""

import importlib
import pkgutil
from datetime import UTC, datetime, timedelta
from itertools import permutations
from uuid import uuid4

import pytest
from sqlalchemy import DateTime, bindparam, func, text, update
from sqlalchemy.exc import IntegrityError

import app
import app.models
from app.core.experiment_status import EXPERIMENT_STATUS
from app.core.ingestion_status import INGESTION_JOB, UPLOADED_FILE
from app.core.job_status import JOB, JOB_TERMINAL
from app.core.response_job_status import RESPONSE_JOB, RESPONSE_JOB_TERMINAL
from app.core.run_status import RUN_STATUS
from app.core.state_machine import MoveRefused, StateMachine, guarded_columns
from app.db.database import SessionLocal, engine
from app.models.domain import ResponseJob, Workspace
from tests.response_fixtures import response_job_probe as response_job_probe
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

_NOW = datetime(2026, 1, 1, tzinfo=UTC)
GUARDED = guarded_columns()
CASES = [
    pytest.param(guarded, source, target, id=f"{guarded.machine.name}:{source}->{target}")
    for guarded in GUARDED
    for source, target in permutations(sorted(guarded.machine.states), 2)
]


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


@pytest.fixture
def workspace_id(requires_postgres):
    with SessionLocal() as db:
        workspace = Workspace(id=uuid4(), slug=f"machine-{uuid4().hex[:8]}", name="Machine")
        db.add(workspace)
        db.commit()
        return workspace.id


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
            "INSERT INTO experiments (workspace_id, name, status, legacy_status) "
            "VALUES (:workspace_id, 'machine probe', :status, :legacy) RETURNING id"
        ),
        {
            "workspace_id": workspace_id,
            "status": status,
            "legacy": "prototype" if status == "legacy" else None,
        },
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
    "lease_token": uuid4(),
    "lease_owner": "machine",
    "claimed_at": func.now(),
    "lease_expires_at": func.now() + timedelta(minutes=1),
    "run_after": func.now(),
    "error_code": "probe_failed",
}


def _response_refusal(row_id, source: str, target: str) -> str:
    if RESPONSE_JOB_TERMINAL.holds(source):
        return f"response job {row_id} is terminal"
    return f"invalid response job transition {source} -> {target}"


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
    RESPONSE_JOB.name: _response_refusal,
    JOB.name: _job_refusal,
}


class _Probe:
    """Insert a row of one machine and name the columns a move into a state also writes."""

    def __init__(self, request, guarded, workspace_id) -> None:
        self.machine = guarded.machine
        self.model = guarded.column.class_
        self.column = guarded.column.key
        self._workspace_id = workspace_id
        self._responses = (
            request.getfixturevalue("response_job_probe")
            if self.machine is RESPONSE_JOB
            else None
        )

    def insert(self, state: str):
        with engine.begin() as connection:
            if self._responses is not None:
                return self._responses.insert(connection, state)
            return INSERTS[self.machine.name](connection, self._workspace_id, state)

    def companions(self, source: str, target: str) -> dict:
        """Return what the declared move, or any declared move into ``target``, also writes.

        An unlisted move carries the columns a listed move into the same state needs, so
        the database refuses it for the pair alone.
        """
        move = self.machine.move(source, target) or next(
            (move for move in self.machine.moves if move.target == target), None
        )
        computed = {name: compute(self.model) for name, compute in move.sets.items()} if move else {}
        computed |= {name: CHOSEN[name] for name in move.chosen} if move else {}
        outcome = self._responses.outcome(target) if self._responses is not None else {}
        return {**computed, **outcome}

    def refusal(self, row_id, source: str, target: str) -> str:
        """Return the message the machine's guard trigger raises for an unlisted move."""
        return REFUSALS[self.machine.name](row_id, source, target)

    def keep(self) -> dict:
        """Return what an update that keeps the state must still write."""
        if self.machine is RESPONSE_JOB:
            return {"control_revision": ResponseJob.control_revision + 1}
        return {}

    def stored(self, row_id) -> str:
        with engine.connect() as connection:
            return connection.execute(
                text(f"SELECT {self.column} FROM {self.model.__tablename__} WHERE id = :id"),
                {"id": row_id},
            ).scalar_one()


@pytest.fixture
def probe(request, workspace_id):
    return lambda guarded: _Probe(request, guarded, workspace_id)


@pytest.mark.parametrize(("guarded", "source", "target"), CASES)
def test_the_database_commits_listed_moves_and_its_guard_refuses_the_rest(
    probe, guarded, source, target
):
    probed = probe(guarded)
    row_id = probed.insert(source)

    model = probed.model
    move = (
        update(model)
        .where(model.id == row_id)
        .values({probed.column: target, **probed.companions(source, target)})
    )
    listed = probed.machine.move(source, target) is not None
    if listed:
        with engine.begin() as connection:
            connection.execute(move)
    else:
        with pytest.raises(IntegrityError) as refused, engine.begin() as connection:
            connection.execute(move)
        assert refused.value.orig.diag.message_primary == probed.refusal(row_id, source, target)

    assert probed.stored(row_id) == (target if listed else source)


@pytest.mark.parametrize("guarded", GUARDED, ids=lambda guarded: guarded.machine.name)
def test_an_update_that_keeps_the_status_passes_the_guard(probe, guarded):
    probed = probe(guarded)
    source = probed.machine.moves[0].source
    row_id = probed.insert(source)
    with engine.begin() as connection:
        connection.execute(
            update(probed.model)
            .where(probed.model.id == row_id)
            .values({probed.column: source, **probed.keep()})
        )

    assert probed.stored(row_id) == source


@pytest.mark.parametrize(("guarded", "source", "target"), CASES)
def test_an_orm_write_of_an_unlisted_move_is_refused_before_flush(
    probe, guarded, source, target
):
    probed = probe(guarded)
    row_id = probed.insert(source)

    with SessionLocal() as db:
        row = db.get(probed.model, row_id)
        if probed.machine.move(source, target) is not None:
            setattr(row, probed.column, target)
            for name, value in probed.companions(source, target).items():
                setattr(row, name, value)
            db.commit()
            assert probed.stored(row_id) == target
        else:
            with pytest.raises(MoveRefused):
                setattr(row, probed.column, target)
            assert getattr(row, probed.column) == source
