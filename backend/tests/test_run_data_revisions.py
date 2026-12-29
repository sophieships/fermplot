"""Focused contract tests for atomic run data revision bumps."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session

from app.models.domain import Workspace
from app.schemas.data_revision import RunDataRevision
from app.services.run_data_revisions import bump_run_data_revisions

_POSTGRES_BIGINT_MAX = 2**63 - 1


def _seed_runs(engine: Engine, revisions: list[int]) -> tuple[UUID, list[UUID]]:
    workspace_id = uuid4()
    run_ids = [uuid4() for _ in revisions]
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO workspaces (id, slug, name)
                VALUES (:workspace_id, :slug, 'Revision tests')
                """
            ),
            {"workspace_id": workspace_id, "slug": f"revision-{workspace_id.hex}"},
        )
        connection.execute(
            text(
                """
                INSERT INTO runs (id, workspace_id, name, data_revision)
                VALUES (:run_id, :workspace_id, :name, :data_revision)
                """
            ),
            [
                {
                    "run_id": run_id,
                    "workspace_id": workspace_id,
                    "name": f"Revision run {index}",
                    "data_revision": revision,
                }
                for index, (run_id, revision) in enumerate(zip(run_ids, revisions, strict=True))
            ],
        )
    return workspace_id, run_ids


def _stored_revisions(engine: Engine, run_ids: list[UUID]) -> dict[UUID, int]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT id, data_revision
                FROM runs
                WHERE id = ANY(:run_ids)
                """
            ),
            {"run_ids": run_ids},
        ).all()
    return {row.id: row.data_revision for row in rows}


def test_value_serializes_canonical_decimal_without_changing_storage_type():
    zero = RunDataRevision(run_id=uuid4(), data_revision=0)
    maximum = RunDataRevision(run_id=uuid4(), data_revision=_POSTGRES_BIGINT_MAX)

    assert isinstance(zero.model_dump()["data_revision"], int)
    assert zero.model_dump(mode="json")["data_revision"] == "0"
    assert maximum.model_dump(mode="json")["data_revision"] == "9223372036854775807"


@pytest.mark.parametrize("invalid", [-1, 2**63, True, "1"])
def test_value_rejects_invalid_internal_revisions(invalid):
    with pytest.raises(ValidationError):
        RunDataRevision(run_id=uuid4(), data_revision=invalid)


@pytest.mark.integration
def test_empty_input_leaves_the_open_transaction_and_pending_state_alone(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    try:
        workspace_id, [run_id] = _seed_runs(engine, [2])
        statements: list[str] = []

        def capture_statement(
            connection,
            cursor,
            statement: str,
            parameters,
            context,
            executemany: bool,
        ) -> None:
            statements.append(statement)

        with Session(engine) as db:
            db.execute(text("UPDATE runs SET data_revision = 9 WHERE id = :id"), {"id": run_id})
            workspace = db.get_one(Workspace, workspace_id)
            workspace.name = "Unflushed rename"
            transaction = db.get_transaction()
            event.listen(engine, "before_cursor_execute", capture_statement)
            try:
                revisions = bump_run_data_revisions(db, workspace_id=workspace_id, run_ids=[])
            finally:
                event.remove(engine, "before_cursor_execute", capture_statement)

            assert (revisions, statements) == ((), [])
            assert db.get_transaction() is transaction
            assert not db.in_nested_transaction()
            assert workspace in db.dirty
            uncommitted = text("SELECT data_revision FROM runs WHERE id = :id")
            with db.no_autoflush:
                assert db.scalar(uncommitted, {"id": run_id}) == 9
            assert _stored_revisions(engine, [run_id]) == {run_id: 2}
    finally:
        engine.dispose()


@pytest.mark.integration
def test_postgres_bumps_distinct_runs_once_in_canonical_order(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    try:
        workspace_id, run_ids = _seed_runs(engine, [7, 0])
        requested = [run_ids[1], run_ids[0], run_ids[0]]
        statements: list[str] = []

        def capture_statement(
            connection,
            cursor,
            statement: str,
            parameters,
            context,
            executemany: bool,
        ) -> None:
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", capture_statement)
        try:
            with Session(engine) as db:
                revisions = bump_run_data_revisions(
                    db,
                    workspace_id=workspace_id,
                    run_ids=requested,
                )
                db.commit()
        finally:
            event.remove(engine, "before_cursor_execute", capture_statement)

        by_id = {item.run_id: item.data_revision for item in revisions}
        update_statements = [
            statement for statement in statements if "UPDATE runs SET" in statement
        ]
        assert [item.run_id for item in revisions] == sorted(set(requested))
        assert by_id == {run_ids[0]: 8, run_ids[1]: 1}
        assert len(update_statements) == 1
        assert _stored_revisions(engine, run_ids) == by_id
    finally:
        engine.dispose()


@pytest.mark.integration
def test_missing_and_mixed_workspace_targets_update_nothing_when_caught_and_committed(
    guarded_database,
):
    engine = create_engine(guarded_database.migration_database_url)
    try:
        workspace_id, [visible_run_id] = _seed_runs(engine, [3])
        other_workspace_id, [hidden_run_id] = _seed_runs(engine, [4])
        expected = {visible_run_id: 3, hidden_run_id: 4}

        for invalid_run_id in (uuid4(), hidden_run_id):
            with Session(engine) as db, db.begin():
                with pytest.raises(
                    RuntimeError,
                    match="did not update every requested run",
                ):
                    bump_run_data_revisions(
                        db,
                        workspace_id=workspace_id,
                        run_ids=[visible_run_id, invalid_run_id],
                    )
            assert _stored_revisions(engine, [visible_run_id, hidden_run_id]) == expected

        assert other_workspace_id != workspace_id
    finally:
        engine.dispose()


@pytest.mark.integration
def test_helper_does_not_autoflush_an_unrelated_dirty_instance(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    try:
        workspace_id, [run_id] = _seed_runs(engine, [2])
        statements: list[str] = []

        def capture_statement(
            connection,
            cursor,
            statement: str,
            parameters,
            context,
            executemany: bool,
        ) -> None:
            statements.append(statement)

        with Session(engine) as db:
            workspace = db.get_one(Workspace, workspace_id)
            workspace.name = "Unrelated pending rename"
            event.listen(engine, "before_cursor_execute", capture_statement)
            try:
                [revision] = bump_run_data_revisions(
                    db,
                    workspace_id=workspace_id,
                    run_ids=[run_id],
                )
            finally:
                event.remove(engine, "before_cursor_execute", capture_statement)

            assert revision.data_revision == 3
            assert workspace in db.dirty
            assert len(statements) == 1
            assert "UPDATE runs SET" in statements[0]
            assert "UPDATE workspaces SET" not in statements[0]
            db.rollback()

        with Session(engine) as db:
            assert db.get_one(Workspace, workspace_id).name == "Revision tests"
        assert _stored_revisions(engine, [run_id]) == {run_id: 2}
    finally:
        engine.dispose()


@pytest.mark.integration
def test_caller_rollback_discards_returned_bump(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    try:
        workspace_id, [run_id] = _seed_runs(engine, [10])

        with Session(engine) as db:
            [revision] = bump_run_data_revisions(
                db,
                workspace_id=workspace_id,
                run_ids=[run_id],
            )
            assert revision.data_revision == 11
            db.rollback()

        assert _stored_revisions(engine, [run_id]) == {run_id: 10}
    finally:
        engine.dispose()


@pytest.mark.integration
def test_concurrent_same_run_bumps_cannot_lose_an_increment(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    try:
        workspace_id, [run_id] = _seed_runs(engine, [0])
        ready = Barrier(2)

        def bump_and_commit() -> int:
            with Session(engine) as db:
                ready.wait(timeout=5)
                [revision] = bump_run_data_revisions(
                    db,
                    workspace_id=workspace_id,
                    run_ids=[run_id],
                )
                db.commit()
                return revision.data_revision

        with ThreadPoolExecutor(max_workers=2) as executor:
            revisions = sorted(executor.map(lambda _index: bump_and_commit(), range(2)))

        assert revisions == [1, 2]
        assert _stored_revisions(engine, [run_id]) == {run_id: 2}
    finally:
        engine.dispose()
