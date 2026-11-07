"""The run status declaration is what the database and the ORM enforce."""

from itertools import permutations
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.run_status import RUN_STATUS
from app.core.state_machine import MoveRefused
from app.db.database import SessionLocal, engine
from app.models.domain import Run, Workspace

pytestmark = [pytest.mark.core, pytest.mark.integration]

PAIRS = list(permutations(sorted(RUN_STATUS.states), 2))


@pytest.fixture
def workspace_id(requires_postgres):
    with SessionLocal() as db:
        workspace = Workspace(id=uuid4(), slug=f"machine-{uuid4().hex[:8]}", name="Machine")
        db.add(workspace)
        db.commit()
        return workspace.id


def _insert(connection, workspace_id, status: str):
    return connection.execute(
        text(
            "INSERT INTO runs (workspace_id, name, status) "
            "VALUES (:workspace_id, 'machine probe', :status) RETURNING id"
        ),
        {"workspace_id": workspace_id, "status": status},
    ).scalar_one()


@pytest.mark.parametrize(("source", "target"), PAIRS)
def test_the_database_commits_listed_moves_and_refuses_the_rest(workspace_id, source, target):
    with engine.begin() as connection:
        run_id = _insert(connection, workspace_id, source)

    move = text("UPDATE runs SET status = :target WHERE id = :run_id")
    if RUN_STATUS.move(source, target) is not None:
        with engine.begin() as connection:
            connection.execute(move, {"target": target, "run_id": run_id})
    else:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(move, {"target": target, "run_id": run_id})

    with engine.connect() as connection:
        stored = connection.execute(
            text("SELECT status FROM runs WHERE id = :run_id"), {"run_id": run_id}
        ).scalar_one()
    assert stored == (target if RUN_STATUS.move(source, target) is not None else source)


def test_an_update_that_keeps_the_status_passes_the_guard(workspace_id):
    with engine.begin() as connection:
        run_id = _insert(connection, workspace_id, "running")
        connection.execute(
            text("UPDATE runs SET status = 'running', name = 'renamed' WHERE id = :run_id"),
            {"run_id": run_id},
        )


@pytest.mark.parametrize(("source", "target"), PAIRS)
def test_an_orm_write_of_an_unlisted_move_is_refused_before_flush(workspace_id, source, target):
    with SessionLocal() as db:
        run = Run(workspace_id=workspace_id, name="orm probe", status=source)
        db.add(run)
        db.commit()
        if RUN_STATUS.move(source, target) is not None:
            run.status = target
            db.commit()
            assert db.get(Run, run.id).status == target
        else:
            with pytest.raises(MoveRefused):
                run.status = target
            assert run.status == source
