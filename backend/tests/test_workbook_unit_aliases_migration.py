"""Workbook unit spellings preserve existing catalog assignments across migration."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS = "gas_flow_kinds_20261130_01"
REVISION = "workbook_aliases_20261130_01"


@pytest.mark.parametrize(
    ("claim", "diagnostic"),
    [
        (
            (
                "INSERT INTO unit_aliases (alias, unit_id) "
                "SELECT '%DO', id FROM units WHERE symbol = '1'"
            ),
            "Alias '%DO' already names another unit",
        ),
        (
            (
                "INSERT INTO unit_aliases (alias, unit_id) "
                "SELECT ' %DO ', id FROM units WHERE symbol = '1'"
            ),
            "Alias ' %DO ' already names another unit",
        ),
        (
            (
                "INSERT INTO units (symbol, name, unit_type) "
                "VALUES (' %DO ', 'Other dissolved oxygen unit', 'dimensionless')"
            ),
            "Unit ' %DO ' already claims the '%DO' spelling",
        ),
    ],
)
def test_upgrade_refuses_conflicting_workbook_spellings(guarded_database, claim, diagnostic):
    target = prepared_target(guarded_database, "workbook_alias_conflict", PREVIOUS)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(claim))

        upgrade = _alembic(target, "upgrade", REVISION)

        assert upgrade.returncode != 0
        assert diagnostic in upgrade.stderr
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "gas_flow_kinds_20261130_01"
            )
    finally:
        engine.dispose()


def test_downgrade_removes_only_the_workbook_aliases_inserted_on_upgrade(guarded_database):
    target = prepared_target(guarded_database, "workbook_alias_downgrade", PREVIOUS)
    engine = create_engine(target.migration_database_url)
    aliases = text(
        "SELECT a.alias, u.symbol FROM unit_aliases a JOIN units u ON a.unit_id = u.id "
        "WHERE a.alias IN ('rpm', 'Celsius', '%DO') ORDER BY a.alias"
    )
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO unit_aliases (alias, unit_id) SELECT '%DO', id FROM units WHERE symbol = '%'"
                )
            )

        upgrade = _alembic(target, "upgrade", REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert connection.execute(aliases).all() == [
                ("%DO", "%"),
                ("Celsius", "C"),
                ("rpm", "RPM"),
            ]

        downgrade = _alembic(target, "downgrade", PREVIOUS)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            assert connection.execute(aliases).all() == [("%DO", "%")]
    finally:
        engine.dispose()
