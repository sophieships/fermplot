"""Revision positive_unit_factor_20261119_01 refuses a unit factor that is not positive."""

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, alembic_config, prepared_target

pytestmark = pytest.mark.integration

_INSERT = (
    "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
    "conversion_factor_numerator, conversion_factor_denominator) "
    "SELECT :symbol, :symbol, unit_type, id, :numerator, :denominator "
    "FROM units WHERE symbol = 'g/L'"
)
_SET = (
    "UPDATE units SET conversion_factor_numerator = :numerator, "
    "conversion_factor_denominator = 1 WHERE symbol = 'factor-mg/L'"
)
_REFUSED = ("23514", "chk_units_factor_ratio")


def _revisions(target) -> tuple[str, str]:
    """Return the positive-factor revision and its parent, found by file name."""
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    (script,) = [
        script
        for script in scripts.walk_revisions()
        if script.path.endswith("_positive_unit_factor.py")
    ]
    return script.revision, script.down_revision


def _factors(engine) -> dict:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT symbol, conversion_factor_numerator, conversion_factor_denominator "
                "FROM units WHERE symbol LIKE 'factor-%'"
            )
        )
        return {row[0]: tuple(row[1:]) for row in rows}


def _version(engine) -> str:
    with engine.connect() as connection:
        return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def test_positive_factors_survive_and_a_factor_that_is_not_positive_is_refused(
    guarded_database,
):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "positive_factor", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(_INSERT), {"symbol": "factor-mg/L", "numerator": 1, "denominator": 1000}
            )

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _factors(engine) == {"factor-mg/L": (1, 1000)}
        for numerator in (0, -1):
            inserted = {"symbol": "factor-new", "numerator": numerator, "denominator": 1}
            assert _refused(engine, _INSERT, inserted) == _REFUSED
            assert _refused(engine, _SET, {"numerator": numerator}) == _REFUSED
        assert _factors(engine) == {"factor-mg/L": (1, 1000)}

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.begin() as connection:
            connection.execute(text(_SET), {"numerator": -1})
        assert _factors(engine) == {"factor-mg/L": (-1, 1)}
        with engine.begin() as connection:
            connection.execute(text(_SET), {"numerator": 1})
        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        checked = _alembic(target, "check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
    finally:
        engine.dispose()


def test_a_unit_whose_factor_is_not_positive_blocks_the_upgrade(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "positive_factor_blocked", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            for symbol, numerator, denominator in (
                ("factor-zero", 0, 1),
                ("factor-negative", -1, 1000),
            ):
                connection.execute(
                    text(_INSERT),
                    {"symbol": symbol, "numerator": numerator, "denominator": denominator},
                )

        upgrade = _alembic(target, "upgrade", revision)

        assert upgrade.returncode != 0
        assert "factor-negative" in upgrade.stderr and "factor-zero" in upgrade.stderr
        assert _version(engine) == previous
        assert _factors(engine) == {"factor-zero": (0, 1), "factor-negative": (-1, 1000)}
    finally:
        engine.dispose()
