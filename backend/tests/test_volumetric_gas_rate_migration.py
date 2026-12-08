"""The volumetric gas calculation unit keeps its exact conversion across a replay."""

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, alembic_config, prepared_target

pytestmark = pytest.mark.integration


def test_volumetric_gas_rate_unit_survives_a_downgrade_and_reupgrade(guarded_database):
    scripts = ScriptDirectory.from_config(alembic_config(guarded_database.migration_database_url))
    revision = scripts.get_revision("volumetric_gas_rate_20261207")
    assert revision is not None and isinstance(revision.down_revision, str)
    previous = revision.down_revision
    target = prepared_target(guarded_database, "volumetric_gas_rate", previous)
    engine = create_engine(target.migration_database_url)
    conversion = text("""
        SELECT unit.id, base.symbol, unit.conversion_factor_numerator,
               unit.conversion_factor_denominator
        FROM units AS unit JOIN units AS base ON base.id = unit.base_unit_id
        WHERE unit.symbol = 'mol/(L·h)'
    """)
    try:
        upgrade = _alembic(target, "upgrade", revision.revision)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            registered = connection.execute(conversion).one()
        assert tuple(registered[1:]) == ("mmol/L*hr", 1000, 1)

        for operation, destination in (("downgrade", previous), ("upgrade", revision.revision)):
            migrated = _alembic(target, operation, destination)
            assert migrated.returncode == 0, migrated.stderr
            with engine.connect() as connection:
                assert connection.execute(conversion).one() == registered
    finally:
        engine.dispose()
