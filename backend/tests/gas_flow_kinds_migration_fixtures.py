"""Revision lookup and stored gas-flow factors shared by the gas_flow_kinds_20261130_01 tests."""

from alembic.script import ScriptDirectory
from sqlalchemy import text

from tests.migration_fixtures import alembic_config


def _revisions(target) -> tuple[str, str]:
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    (script,) = [
        script for script in scripts.walk_revisions() if script.path.endswith("_gas_flow_kinds.py")
    ]
    assert isinstance(script.down_revision, str)
    return script.revision, script.down_revision


def _stored_factors(connection) -> dict[str, tuple[int, int]]:
    rows = connection.execute(
        text(
            "SELECT u.symbol, u.conversion_factor_numerator AS n, "
            "u.conversion_factor_denominator AS d FROM units u "
            "JOIN units base ON base.id = u.base_unit_id WHERE base.symbol = 'mol/h'"
        )
    ).all()
    return {row.symbol: (row.n, row.d) for row in rows}
