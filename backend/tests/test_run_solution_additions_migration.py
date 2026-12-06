"""Run solution addition constraints, cascades and audit target lifecycle."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from psycopg import IntegrityError as PostgresIntegrityError
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import Workspace
from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "addition_units_20261202_01"
REVISION = "solution_additions_20261202_01"

_AUDIT = (
    "INSERT INTO audit_logs (actor, action, target_type, target_id) "
    "VALUES ('tester', 'create', :target, :id)"
)


@pytest.fixture
def recipe(guarded_database):
    target = prepared_target(guarded_database, "run_solution_additions", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        run_id, solution_id = _recipe(engine)
        upgrade = _alembic(target, "upgrade", REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        yield target, engine, run_id, solution_id
    finally:
        engine.dispose()


def _recipe(engine):
    with Session(engine) as db:
        workspace_id = db.scalar(select(Workspace.id).order_by(Workspace.slug).limit(1))
        run_id = db.scalar(
            text(
                "INSERT INTO runs (workspace_id, name, status) VALUES (:workspace, 'Run', 'completed') RETURNING id"
            ),
            {"workspace": workspace_id},
        )
        solution_id = db.scalar(
            text(
                "INSERT INTO run_solutions "
                "(workspace_id, run_id, name, principal_id, actor_name, declared_at) "
                "VALUES (:workspace, :run, 'Batch medium', :principal, 'Lab technician', :time) "
                "RETURNING id"
            ),
            {
                "workspace": workspace_id,
                "run": run_id,
                "principal": uuid4(),
                "time": datetime(2026, 1, 1, tzinfo=UTC),
            },
        )
        db.commit()
    return run_id, solution_id


def _addition(db, run_id, solution_id, *, time_hours=-0.5, amount=50):
    return db.scalar(
        text(
            "INSERT INTO run_solution_additions "
            "(id, solution_id, run_id, time_hours, amount, unit_id, principal_id, actor_name, declared_at) "
            "SELECT :id, :solution, :run, :time, :amount, id, :principal, 'Lab technician', CURRENT_TIMESTAMP "
            "FROM units WHERE symbol = 'mL' RETURNING id"
        ),
        {
            "id": uuid4(),
            "solution": solution_id,
            "run": run_id,
            "principal": uuid4(),
            "time": time_hours,
            "amount": amount,
        },
    )


def _addition_refusal(db, run_id, solution_id, **fields):
    with pytest.raises(IntegrityError) as error:
        _addition(db, run_id, solution_id, **fields)
    original = error.value.orig
    assert isinstance(original, PostgresIntegrityError)
    return original.sqlstate, original.diag.constraint_name


@pytest.mark.parametrize("amount", [0, -50, float("inf"), float("nan")])
def test_an_amount_must_be_positive_and_finite(recipe, amount):
    _, engine, run_id, solution_id = recipe
    with Session(engine) as db:
        assert _addition_refusal(db, run_id, solution_id, amount=amount) == (
            "23514",
            "chk_run_solution_additions_amount",
        )


@pytest.mark.parametrize("time_hours", [float("-inf"), float("inf"), float("nan")])
def test_an_addition_time_is_finite(recipe, time_hours):
    _, engine, run_id, solution_id = recipe
    with Session(engine) as db:
        assert _addition_refusal(db, run_id, solution_id, time_hours=time_hours) == (
            "23514",
            "chk_run_solution_additions_time",
        )


def test_an_addition_belongs_to_a_solution_of_its_own_run(recipe):
    _, engine, run_id, solution_id = recipe
    with Session(engine) as db:
        other = db.scalar(
            text(
                "INSERT INTO runs (workspace_id, name) SELECT workspace_id, 'Other run' FROM runs WHERE id = :id RETURNING id"
            ),
            {"id": run_id},
        )
        assert _addition_refusal(db, other, solution_id) == (
            "23503",
            "run_solution_additions_solution_id_fkey",
        )


@pytest.mark.parametrize("owner", ["solution", "run"])
def test_deleting_a_solution_or_its_run_deletes_its_additions(recipe, owner):
    _, engine, run_id, solution_id = recipe
    with Session(engine) as db, db.begin():
        addition_id = _addition(db, run_id, solution_id)
        assert (
            db.scalar(
                text("SELECT time_hours FROM run_solution_additions WHERE id = :id"),
                {"id": addition_id},
            )
            == -0.5
        )
        if owner == "solution":
            db.execute(text("DELETE FROM run_solutions WHERE id = :id"), {"id": solution_id})
        else:
            db.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run_id})
        assert db.scalar(text("SELECT count(*) FROM run_solution_additions")) == 0


def test_downgrade_drops_the_table_and_the_audit_target(recipe):
    target, engine, run_id, solution_id = recipe
    with Session(engine) as db, db.begin():
        addition_id = _addition(db, run_id, solution_id)
        db.execute(
            text(_AUDIT),
            [
                {"target": "run_solution_addition", "id": str(addition_id)},
                {"target": "run_solution", "id": str(solution_id)},
            ],
        )

    downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)

    assert downgrade.returncode == 0, downgrade.stderr
    assert not inspect(engine).has_table("run_solution_additions")
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT target_type FROM audit_logs WHERE target_id IN (:addition, :solution)"),
            {"addition": str(addition_id), "solution": str(solution_id)},
        ).scalars().all() == ["run_solution"]
    assert _refused(
        engine, _AUDIT, {"target": "run_solution_addition", "id": str(addition_id)}
    ) == (
        "23514",
        "audit_logs_target_type_check",
    )


def test_initial_charge_backfill_and_downgrade_preserve_deliveries(guarded_database):
    previous = "response_choices_20261206"
    target = prepared_target(guarded_database, "initial_charges", previous)
    engine = create_engine(target.migration_database_url)
    original_rows = text("SELECT * FROM run_solution_additions ORDER BY time_hours")
    try:
        run_id, solution_id = _recipe(engine)
        with Session(engine) as db, db.begin():
            ids = [_addition(db, run_id, solution_id, time_hours=hour) for hour in (-1, 0, 2)]
            original = db.execute(original_rows).all()

        upgrade = _alembic(target, "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as db:
            assert db.execute(
                text("SELECT id, kind FROM run_solution_additions ORDER BY time_hours")
            ).all() == list(zip(ids, ("initial_charge", "initial_charge", "addition"), strict=True))

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as db:
            assert db.execute(original_rows).all() == original
    finally:
        engine.dispose()
