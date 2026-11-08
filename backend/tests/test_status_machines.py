"""Each declared status machine is what the database and the ORM enforce."""

from itertools import permutations
from uuid import uuid4

import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError

from app.core.experiment_status import EXPERIMENT_STATUS
from app.core.ingestion_status import INGESTION_JOB, UPLOADED_FILE
from app.core.response_job_status import RESPONSE_JOB
from app.core.run_status import RUN_STATUS
from app.core.state_machine import MoveRefused
from app.db.database import SessionLocal, engine
from app.models.domain import (
    Experiment,
    IngestionJob,
    ResponseJob,
    Run,
    UploadedFile,
    Workspace,
)
from tests.response_fixtures import response_job_probe as response_job_probe
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

MACHINES = (RUN_STATUS, INGESTION_JOB, UPLOADED_FILE, EXPERIMENT_STATUS, RESPONSE_JOB)
MODELS = {
    RUN_STATUS.name: Run,
    INGESTION_JOB.name: IngestionJob,
    UPLOADED_FILE.name: UploadedFile,
    EXPERIMENT_STATUS.name: Experiment,
    RESPONSE_JOB.name: ResponseJob,
}
COLUMNS = {RESPONSE_JOB.name: "state"}
CASES = [
    pytest.param(machine, source, target, id=f"{machine.name}:{source}->{target}")
    for machine in MACHINES
    for source, target in permutations(sorted(machine.states), 2)
]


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


INSERTS = {
    RUN_STATUS.name: _run,
    INGESTION_JOB.name: _job,
    UPLOADED_FILE.name: _upload,
    EXPERIMENT_STATUS.name: _experiment,
}


class _Probe:
    """Insert a row of one machine and name the columns a move into a state also writes."""

    def __init__(self, request, machine, workspace_id) -> None:
        self.machine = machine
        self.model = MODELS[machine.name]
        self.column = COLUMNS.get(machine.name, "status")
        self._workspace_id = workspace_id
        self._responses = (
            request.getfixturevalue("response_job_probe") if machine is RESPONSE_JOB else None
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
        outcome = self._responses.outcome(target) if self._responses is not None else {}
        return {**computed, **outcome}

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
    return lambda machine: _Probe(request, machine, workspace_id)


@pytest.mark.parametrize(("machine", "source", "target"), CASES)
def test_the_database_commits_listed_moves_and_refuses_the_rest(probe, machine, source, target):
    probed = probe(machine)
    row_id = probed.insert(source)

    model = probed.model
    move = (
        update(model)
        .where(model.id == row_id)
        .values({probed.column: target, **probed.companions(source, target)})
    )
    listed = machine.move(source, target) is not None
    if listed:
        with engine.begin() as connection:
            connection.execute(move)
    else:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(move)

    assert probed.stored(row_id) == (target if listed else source)


@pytest.mark.parametrize("machine", MACHINES, ids=lambda m: m.name)
def test_an_update_that_keeps_the_status_passes_the_guard(probe, machine):
    probed = probe(machine)
    source = machine.moves[0].source
    row_id = probed.insert(source)
    with engine.begin() as connection:
        connection.execute(
            update(probed.model)
            .where(probed.model.id == row_id)
            .values({probed.column: source, **probed.keep()})
        )

    assert probed.stored(row_id) == source


@pytest.mark.parametrize(("machine", "source", "target"), CASES)
def test_an_orm_write_of_an_unlisted_move_is_refused_before_flush(
    probe, machine, source, target
):
    probed = probe(machine)
    row_id = probed.insert(source)

    with SessionLocal() as db:
        row = db.get(probed.model, row_id)
        if machine.move(source, target) is not None:
            setattr(row, probed.column, target)
            for name, value in probed.companions(source, target).items():
                setattr(row, name, value)
            db.commit()
            assert probed.stored(row_id) == target
        else:
            with pytest.raises(MoveRefused):
                setattr(row, probed.column, target)
            assert getattr(row, probed.column) == source
