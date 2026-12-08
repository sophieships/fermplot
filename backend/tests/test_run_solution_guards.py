"""Database constraints on solutions and their lines."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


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
def recipes(migrated_engine):
    run = uuid4()
    medium = _solution(run, "Medium")
    stock = _solution(run, "Stock")
    with migrated_engine.begin() as connection:
        connection.execute(text(_RUN), {"run": run})
        connection.execute(text("INSERT INTO species (code, name) VALUES ('solute', 'Solute')"))
        connection.execute(text(_SOLUTION), [medium, stock])
    return migrated_engine, run, medium["solution"], stock["solution"]


def _stock_line(run, medium, stock, *, species=None):
    return {
        "line": uuid4(),
        "solution": medium,
        "run": run,
        "species": species,
        "nested": stock,
    }


def test_a_line_names_a_species_or_a_solution_not_both(recipes):
    engine, run, medium, stock = recipes
    assert _refused(engine, _LINE, _stock_line(run, medium, stock, species="solute")) == (
        "23514",
        "chk_run_solution_lines_target",
    )


def test_a_solution_cannot_name_itself_directly(recipes):
    engine, run, medium, _ = recipes
    assert _refused(engine, _LINE, _stock_line(run, medium, medium)) == (
        "23514",
        "chk_run_solution_lines_not_itself",
    )


def test_a_density_states_its_source(recipes):
    engine, run, _, _ = recipes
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
    engine, run, _, _ = recipes
    assert _refused(
        engine, _SOLUTION, _solution(run, "Feed", resolution=resolution, changes=changes)
    ) == ("23514", "chk_run_solutions_bottle_changes")


def test_a_name_is_unique_in_a_run_ignoring_case(recipes):
    engine, run, _, _ = recipes
    assert _refused(engine, _SOLUTION, _solution(run, "mEDIUM")) == (
        "23505",
        "uq_run_solutions_run_name",
    )


def test_a_stock_another_solution_names_cannot_be_deleted(recipes):
    engine, run, medium, stock = recipes
    with engine.begin() as connection:
        connection.execute(text(_LINE), _stock_line(run, medium, stock))
    assert _refused(engine, "DELETE FROM run_solutions WHERE id = :stock", {"stock": stock}) == (
        "23503",
        "run_solution_lines_nested_solution_id_fkey",
    )


def test_deleting_the_run_deletes_its_solutions_and_lines(recipes):
    engine, run, medium, stock = recipes
    with engine.begin() as connection:
        connection.execute(text(_LINE), _stock_line(run, medium, stock))
        connection.execute(text("DELETE FROM runs WHERE id = :run"), {"run": run})
        for table in ("run_solutions", "run_solution_lines"):
            count = connection.scalar(
                text(f"SELECT count(*) FROM {table} WHERE run_id = :run"), {"run": run}
            )
            assert count == 0
