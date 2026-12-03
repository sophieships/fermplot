"""Run solution constraints and the lifecycle of the solution audit target."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "solution_units_20261202_01"
REVISION = "run_solutions_20261202_01"

_RUN = (
    "INSERT INTO runs (id, workspace_id, name, status) "
    "SELECT :run, id, 'recipes', 'completed' FROM workspaces ORDER BY slug LIMIT 1"
)
_SOLUTION = (
    "INSERT INTO run_solutions (id, workspace_id, run_id, name, principal_id, actor_name, "
    "declared_at, density_g_per_l, density_source, resolution_g, bottle_change_hours) "
    "SELECT :solution, workspace_id, id, :name, :principal, 'tester', now(), "
    ":density, :source, :resolution, :changes FROM runs WHERE id = :run"
)
_LINE = (
    "INSERT INTO run_solution_lines (id, solution_id, run_id, position, species_code, "
    "nested_solution_id, value, unit_id) "
    "VALUES (:line, :solution, :run, 0, :species, :nested, 20, "
    "(SELECT id FROM units WHERE symbol = 'mL/L'))"
)
_AUDIT = (
    "INSERT INTO audit_logs (actor, action, target_type, target_id) "
    "VALUES ('tester', 'create', :target, :id)"
)


def _solution(run, name, **fields):
    return {
        "solution": uuid4(),
        "run": run,
        "name": name,
        "principal": uuid4(),
        "density": None,
        "source": None,
        "resolution": None,
        "changes": None,
        **fields,
    }


@pytest.fixture
def recipes(guarded_database):
    target = prepared_target(guarded_database, "run_solutions", PREVIOUS_REVISION)
    upgrade = _alembic(target, "upgrade", REVISION)
    assert upgrade.returncode == 0, upgrade.stderr
    run = uuid4()
    medium = _solution(run, "Medium")
    stock = _solution(run, "Stock")
    with create_engine(target.migration_database_url).connect() as connection:
        engine = connection.engine
        try:
            with connection.begin():
                connection.execute(text(_RUN), {"run": run})
                connection.execute(
                    text("INSERT INTO species (code, name) VALUES ('solute', 'Solute')")
                )
                connection.execute(text(_SOLUTION), [medium, stock])
            yield target, engine, run, medium["solution"], stock["solution"]
        finally:
            connection.close()
            engine.dispose()


def _stock_line(run, medium, stock, *, species=None):
    return {
        "line": uuid4(),
        "solution": medium,
        "run": run,
        "species": species,
        "nested": stock,
    }


def test_a_line_names_a_species_or_a_solution_not_both(recipes):
    _, engine, run, medium, stock = recipes
    assert _refused(engine, _LINE, _stock_line(run, medium, stock, species="solute")) == (
        "23514",
        "chk_run_solution_lines_target",
    )


def test_a_solution_cannot_name_itself_directly(recipes):
    _, engine, run, medium, _ = recipes
    assert _refused(engine, _LINE, _stock_line(run, medium, medium)) == (
        "23514",
        "chk_run_solution_lines_not_itself",
    )


def test_a_density_states_its_source(recipes):
    _, engine, run, _, _ = recipes
    assert _refused(engine, _SOLUTION, _solution(run, "Feed", density=1200.0)) == (
        "23514",
        "chk_run_solutions_density",
    )


@pytest.mark.parametrize(
    ("resolution", "changes"),
    [(None, [1.0]), (2.0, []), (2.0, [None]), (2.0, [float("nan")]), (2.0, [[1.0]])],
)
def test_bottle_changes_need_a_resolution_and_a_nonempty_finite_vector(
    recipes, resolution, changes
):
    _, engine, run, _, _ = recipes
    assert _refused(
        engine, _SOLUTION, _solution(run, "Feed", resolution=resolution, changes=changes)
    ) == ("23514", "chk_run_solutions_bottle_changes")


def test_a_name_is_unique_in_a_run_ignoring_case(recipes):
    _, engine, run, _, _ = recipes
    assert _refused(engine, _SOLUTION, _solution(run, "mEDIUM")) == (
        "23505",
        "uq_run_solutions_run_name",
    )


def test_a_stock_another_solution_names_cannot_be_deleted(recipes):
    _, engine, run, medium, stock = recipes
    with engine.begin() as connection:
        connection.execute(text(_LINE), _stock_line(run, medium, stock))
    assert _refused(engine, "DELETE FROM run_solutions WHERE id = :stock", {"stock": stock}) == (
        "23503",
        "run_solution_lines_nested_solution_id_fkey",
    )


def test_deleting_the_run_deletes_its_solutions_and_lines(recipes):
    _, engine, run, medium, stock = recipes
    with engine.begin() as connection:
        connection.execute(text(_LINE), _stock_line(run, medium, stock))
        connection.execute(text("DELETE FROM runs WHERE id = :run"), {"run": run})
        for table in ("run_solutions", "run_solution_lines"):
            count = connection.scalar(
                text(f"SELECT count(*) FROM {table} WHERE run_id = :run"), {"run": run}
            )
            assert count == 0


def test_downgrade_drops_the_tables_and_the_audit_target(recipes):
    target, engine, run, _, stock = recipes
    with engine.begin() as connection:
        connection.execute(
            text(_AUDIT),
            [{"target": "run_solution", "id": str(stock)}, {"target": "run", "id": str(run)}],
        )
    downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert downgrade.returncode == 0, downgrade.stderr
    assert not inspect(engine).has_table("run_solutions")
    assert not inspect(engine).has_table("run_solution_lines")
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT target_type FROM audit_logs WHERE target_id IN (:stock, :run)"),
            {"stock": str(stock), "run": str(run)},
        ).scalars().all() == ["run"]
    assert _refused(engine, _AUDIT, {"target": "run_solution", "id": str(stock)}) == (
        "23514",
        "audit_logs_target_type_check",
    )
