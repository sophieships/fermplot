"""Solution strength units across upgrade, rerun and downgrade."""

from fractions import Fraction

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "run_volume_sources_20261201_01"
UNITS_REVISION = "solution_units_20261202_01"
EXPECTED = {
    "g/kg": (None, None),
    "mL/L": (None, None),
    "% w/w": ("g/kg", Fraction(10)),
    "% w/v": ("g/L", Fraction(10)),
    "M": ("mM", Fraction(1000)),
    "% v/v": ("mL/L", Fraction(10)),
}


@pytest.fixture
def target_and_engine(guarded_database):
    target = prepared_target(guarded_database, "solution_units", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        yield target, engine
    finally:
        engine.dispose()


def _resolved(connection):
    rows = connection.execute(
        text(
            "SELECT u.symbol, base.symbol AS base, u.conversion_factor_numerator AS numerator, "
            "u.conversion_factor_denominator AS denominator "
            "FROM units u LEFT JOIN units base ON base.id = u.base_unit_id "
            "WHERE u.symbol = ANY(:spellings)"
        ),
        {"spellings": list(EXPECTED)},
    )
    return {
        row.symbol: (
            row.base,
            None if row.numerator is None else Fraction(row.numerator, row.denominator),
        )
        for row in rows
    }


def _counts(connection):
    return connection.execute(
        text("SELECT (SELECT count(*) FROM units), (SELECT count(*) FROM unit_aliases)")
    ).one()


def _ids(connection):
    return dict(
        connection.execute(
            text("SELECT symbol, id FROM units WHERE symbol = ANY(:spellings)"),
            {"spellings": list(EXPECTED)},
        ).all()
    )


def test_the_strength_units_resolve_with_their_factors(target_and_engine):
    target, engine = target_and_engine
    with engine.connect() as connection:
        assert _resolved(connection) == {}
        units, aliases = _counts(connection)

    upgrade = _alembic(target, "upgrade", UNITS_REVISION)

    assert upgrade.returncode == 0, upgrade.stderr
    with engine.connect() as connection:
        assert _resolved(connection) == EXPECTED
        assert _counts(connection) == (units + 6, aliases)


def test_a_rerun_reuses_rows_of_the_same_meaning(target_and_engine):
    target, engine = target_and_engine
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO units (symbol, name, unit_type) "
                "VALUES ('g/kg', 'g/kg', 'mass_fraction')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                "conversion_factor_numerator, conversion_factor_denominator) "
                "SELECT 'M', 'M', 'concentration', id, 1000, 1 FROM units WHERE symbol = 'mM'"
            )
        )
        preexisting = _ids(connection)

    upgrade = _alembic(target, "upgrade", UNITS_REVISION)
    assert upgrade.returncode == 0, upgrade.stderr
    with engine.connect() as connection:
        after_upgrade = _ids(connection)
        assert {symbol: after_upgrade[symbol] for symbol in preexisting} == preexisting
        counts = _counts(connection)

    downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert downgrade.returncode == 0, downgrade.stderr
    rerun = _alembic(target, "upgrade", UNITS_REVISION)

    assert rerun.returncode == 0, rerun.stderr
    with engine.connect() as connection:
        assert _ids(connection) == after_upgrade
        assert _counts(connection) == counts


@pytest.mark.parametrize(
    ("statement", "refusal"),
    [
        (
            (
                "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                "conversion_factor_numerator, conversion_factor_denominator) "
                "SELECT 'M', 'M', 'concentration', id, 10, 1 FROM units WHERE symbol = 'mM'"
            ),
            "Existing unit 'M'",
        ),
        (
            "INSERT INTO units (symbol, name, unit_type) VALUES ('g/kg', 'ratio', 'dimensionless')",
            "Existing unit 'g/kg'",
        ),
        (
            "INSERT INTO units (symbol, name, unit_type) VALUES (' % w/w', 'ratio', 'mass_fraction')",
            "Unit ' % w/w' already claims the '% w/w' spelling",
        ),
        (
            "INSERT INTO unit_aliases (unit_id, alias) SELECT id, '% v/v' FROM units WHERE symbol = '%'",
            "Alias '% v/v' already names unit",
        ),
    ],
    ids=["factor", "root_type", "padded_symbol", "alias"],
)
def test_a_conflicting_row_is_refused_by_name(target_and_engine, statement, refusal):
    target, engine = target_and_engine
    with engine.begin() as connection:
        connection.execute(text(statement))
        before = _counts(connection)

    upgrade = _alembic(target, "upgrade", UNITS_REVISION)

    assert upgrade.returncode != 0
    assert refusal in upgrade.stderr
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS_REVISION
        )
        assert _counts(connection) == before


def test_downgrade_keeps_the_units(target_and_engine):
    target, engine = target_and_engine
    upgrade = _alembic(target, "upgrade", UNITS_REVISION)
    assert upgrade.returncode == 0, upgrade.stderr

    downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)

    assert downgrade.returncode == 0, downgrade.stderr
    with engine.connect() as connection:
        assert _resolved(connection) == EXPECTED
