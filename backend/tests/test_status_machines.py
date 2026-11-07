"""Each declared status machine is what the database and the ORM enforce."""

from itertools import permutations
from uuid import uuid4

import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError

from app.core.experiment_status import EXPERIMENT_STATUS
from app.core.ingestion_status import INGESTION_JOB, UPLOADED_FILE
from app.core.run_status import RUN_STATUS
from app.core.state_machine import MoveRefused
from app.db.database import SessionLocal, engine
from app.models.domain import Experiment, IngestionJob, Run, UploadedFile, Workspace

pytestmark = [pytest.mark.core, pytest.mark.integration]

MACHINES = (RUN_STATUS, INGESTION_JOB, UPLOADED_FILE, EXPERIMENT_STATUS)
MODELS = {
    RUN_STATUS.name: Run,
    INGESTION_JOB.name: IngestionJob,
    UPLOADED_FILE.name: UploadedFile,
    EXPERIMENT_STATUS.name: Experiment,
}
TABLES = {name: model.__tablename__ for name, model in MODELS.items()}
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


def _insert(machine, connection, workspace_id, status: str):
    insert = {
        RUN_STATUS.name: _run,
        INGESTION_JOB.name: _job,
        UPLOADED_FILE.name: _upload,
        EXPERIMENT_STATUS.name: _experiment,
    }
    return insert[machine.name](connection, workspace_id, status)


def _stored(machine, row_id):
    with engine.connect() as connection:
        return connection.execute(
            text(f"SELECT status FROM {TABLES[machine.name]} WHERE id = :id"), {"id": row_id}
        ).scalar_one()


@pytest.mark.parametrize(("machine", "source", "target"), CASES)
def test_the_database_commits_listed_moves_and_refuses_the_rest(
    workspace_id, machine, source, target
):
    with engine.begin() as connection:
        row_id = _insert(machine, connection, workspace_id, source)

    model = MODELS[machine.name]
    declared = machine.move(source, target)
    companions = (
        {name: compute(model) for name, compute in declared.sets.items()} if declared else {}
    )
    move = update(model).where(model.id == row_id).values(status=target, **companions)
    listed = declared is not None
    if listed:
        with engine.begin() as connection:
            connection.execute(move)
    else:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(move)

    assert _stored(machine, row_id) == (target if listed else source)


@pytest.mark.parametrize("machine", MACHINES, ids=lambda m: m.name)
def test_an_update_that_keeps_the_status_passes_the_guard(workspace_id, machine):
    source = sorted(machine.states)[0]
    with engine.begin() as connection:
        row_id = _insert(machine, connection, workspace_id, source)
        connection.execute(
            text(f"UPDATE {TABLES[machine.name]} SET status = :status WHERE id = :id"),
            {"status": source, "id": row_id},
        )

    assert _stored(machine, row_id) == source


@pytest.mark.parametrize(("machine", "source", "target"), CASES)
def test_an_orm_write_of_an_unlisted_move_is_refused_before_flush(
    workspace_id, machine, source, target
):
    with engine.begin() as connection:
        row_id = _insert(machine, connection, workspace_id, source)

    with SessionLocal() as db:
        model = MODELS[machine.name]
        row = db.get(model, row_id)
        declared = machine.move(source, target)
        if declared is not None:
            row.status = target
            for name, compute in declared.sets.items():
                setattr(row, name, compute(model))
            db.commit()
            assert _stored(machine, row_id) == target
        else:
            with pytest.raises(MoveRefused):
                row.status = target
            assert row.status == source
