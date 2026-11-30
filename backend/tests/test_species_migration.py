"""Revision species_20261127_01 seeds the species catalogue and keys a metric's species to it."""

from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import _alembic, alembic_config, prepared_target

pytestmark = pytest.mark.integration


def _revisions(target) -> tuple[str, str]:
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    (script,) = [
        script for script in scripts.walk_revisions() if script.path.endswith("_species.py")
    ]
    return script.revision, script.down_revision


def _metric(connection, code: str, species: str) -> str:
    return str(
        connection.execute(
            text(
                "INSERT INTO measurement_types (code, name, quantity_kind, species) "
                "VALUES (:code, :code, 'concentration', :species) RETURNING id"
            ),
            {"code": code, "species": species},
        ).scalar_one()
    )


def test_upgrade_seeds_the_catalogue_and_keys_a_metric_to_it_and_downgrade_drops_it(
    guarded_database,
):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "species", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            glucose = _metric(connection, "probe_glucose", "glucose")
            xylose = _metric(connection, "probe_xylose", "xylose")

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr

        with engine.connect() as connection:
            rows = {
                code: (name, formula)
                for code, name, formula in connection.execute(
                    text("SELECT code, name, formula FROM species")
                )
            }
            parts = connection.execute(
                text(
                    "SELECT gives_species, gives_moles FROM species_parts "
                    "WHERE species_code = 'magnesium_sulfate_heptahydrate' ORDER BY 1"
                )
            ).all()
        assert rows["glucose"] == ("Glucose", "C6H12O6")
        assert rows["xylose"] == ("xylose", None)
        assert parts == [("magnesium", 1.0), ("sulfate", 1.0), ("water", 7.0)]
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text("UPDATE measurement_types SET species = 'unheard_of' WHERE id = :id"),
                {"id": xylose},
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text("UPDATE measurement_types SET reported_as = 'glucose' WHERE id = :id"),
                {"id": glucose},
            )

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr

        stored = inspect(engine)
        assert {"species", "species_parts"}.isdisjoint(stored.get_table_names())
        assert "reported_as" not in {
            column["name"] for column in stored.get_columns("measurement_types")
        }
    finally:
        engine.dispose()


def test_a_metric_species_of_any_code_survives_the_upgrade(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "species_codes", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            codes = {f"probe_{uuid4().hex[:8]}" for _ in range(3)}
            for code in codes:
                _metric(connection, code, code)
        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            names = dict(
                connection.execute(
                    text("SELECT code, name FROM species WHERE code = ANY(:codes)"),
                    {"codes": sorted(codes)},
                ).all()
            )
        assert names == {code: code for code in codes}
    finally:
        engine.dispose()
