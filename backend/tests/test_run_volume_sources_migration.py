"""Revision run_volume_sources_20261201_01 adds one volume-source declaration per run."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "sample_volume_20261201_01"
REVISION = "run_volume_sources_20261201_01"

_RUN = (
    "INSERT INTO runs (id, workspace_id, name, status) "
    "SELECT :run, id, 'volume', 'completed' FROM workspaces ORDER BY slug LIMIT 1"
)
_METRIC = (
    "INSERT INTO measurement_types (id, code, name, quantity_kind) "
    "VALUES (:metric, 'broth_mass', 'Broth mass', 'vessel_mass')"
)
_DECLARE = (
    "INSERT INTO run_volume_sources (workspace_id, run_id, source, reading, metric_id, "
    "broth_mass_tared, density_form, density_g_per_l, density_start_hours, "
    "density_end_hours, density_source, principal_id, actor_name, declared_at) "
    "SELECT workspace_id, id, :source, :reading, "
    "(SELECT id FROM measurement_types WHERE code = 'broth_mass'), :tared, :form, :g_per_l, "
    ":start, :end, :density_source, :principal, 'tester', now() FROM runs WHERE id = :run"
)
_NONE = {
    "reading": None,
    "tared": None,
    "form": None,
    "g_per_l": None,
    "start": None,
    "end": None,
    "density_source": None,
}
_CONSTANT = {
    **_NONE,
    "source": "weight_over_density",
    "tared": True,
    "form": "constant",
    "g_per_l": 1070.0,
    "density_source": "Supplier sheet",
}


_REFUSED = (
    ({**_NONE, "source": "measured"}, "chk_run_volume_sources_reading"),
    ({**_CONSTANT, "tared": False}, "chk_run_volume_sources_tared"),
    (
        {**_NONE, "source": "weight_over_density", "tared": True},
        "chk_run_volume_sources_density_form",
    ),
    ({**_CONSTANT, "density_source": " "}, "chk_run_volume_sources_density_source"),
    ({**_CONSTANT, "start": 0.0}, "chk_run_volume_sources_density_fields"),
    (
        {**_CONSTANT, "form": "value", "density_source": None, "start": 5.0, "end": 4.0},
        "chk_run_volume_sources_density_range",
    ),
)


def test_the_table_refuses_an_incomplete_declaration_and_keeps_one_per_run(guarded_database):
    target = prepared_target(guarded_database, "run_volume_sources", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        upgrade = _alembic(target, "upgrade", REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        run = uuid4()
        with engine.begin() as connection:
            connection.execute(text(_METRIC), {"metric": uuid4()})
            connection.execute(text(_RUN), {"run": run})
            connection.execute(text(_DECLARE), {**_CONSTANT, "run": run, "principal": uuid4()})

        refused = [
            _refused(engine, _DECLARE, {**declaration, "run": run, "principal": uuid4()})
            for declaration, _ in _REFUSED
        ]
        second = _refused(engine, _DECLARE, {**_CONSTANT, "run": run, "principal": uuid4()})
        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)

        assert refused == [("23514", constraint) for _, constraint in _REFUSED]
        assert second == ("23505", "uq_run_volume_sources_run")
        assert downgrade.returncode == 0, downgrade.stderr
    finally:
        engine.dispose()
