"""Revision analyser_units_20261115_01 adds the units and aliases the analyser readers state."""

from fractions import Fraction

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "staged_sources_20261115_01"
UNITS_REVISION = "analyser_units_20261115_01"
SPELLINGS = ("cells/mL", "mg/L", "U/L", "mmol/L", "mmol/l")


def _resolved(connection) -> dict[str, tuple[str, str | None, Fraction | None]]:
    rows = connection.execute(
        text(
            "SELECT spelling.text, u.symbol, base.symbol AS base, "
            "u.conversion_factor_numerator AS numerator, "
            "u.conversion_factor_denominator AS denominator "
            "FROM unnest(CAST(:spellings AS text[])) AS spelling(text) "
            "JOIN (SELECT id, symbol AS text FROM units "
            "      UNION ALL SELECT unit_id, alias FROM unit_aliases) entry "
            "  ON entry.text = spelling.text "
            "JOIN units u ON u.id = entry.id "
            "LEFT JOIN units base ON base.id = u.base_unit_id"
        ),
        {"spellings": list(SPELLINGS)},
    )
    return {
        row.text: (
            row.symbol,
            row.base,
            None if row.numerator is None else Fraction(row.numerator, row.denominator),
        )
        for row in rows
    }


def _counts(connection) -> tuple[int, int]:
    return connection.execute(
        text("SELECT (SELECT count(*) FROM units), (SELECT count(*) FROM unit_aliases)")
    ).one()


def _version(connection) -> str:
    return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


EXPECTED = {
    "cells/mL": ("cells/mL", "10^6 cells/mL", Fraction(1, 1_000_000)),
    "mg/L": ("mg/L", "g/L", Fraction(1, 1000)),
    "U/L": ("U/L", None, None),
    "mmol/L": ("mM", None, None),
    "mmol/l": ("mM", None, None),
}


def test_the_analyser_spellings_resolve_to_units_that_convert_as_stated(guarded_database):
    target = prepared_target(guarded_database, "analyser_units", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.connect() as connection:
            assert _resolved(connection) == {}
            units, aliases = _counts(connection)

        upgrade = _alembic(target, "upgrade", UNITS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert _resolved(connection) == EXPECTED
            assert _counts(connection) == (units + 3, aliases + 2)

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", UNITS_REVISION)
        assert again.returncode == 0, again.stderr
        with engine.connect() as connection:
            assert _resolved(connection) == EXPECTED
            assert _counts(connection) == (units + 3, aliases + 2)
    finally:
        engine.dispose()


def test_rows_that_already_mean_the_same_are_reused(guarded_database):
    target = prepared_target(guarded_database, "analyser_units_reuse", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                    "conversion_factor_numerator, conversion_factor_denominator) "
                    "SELECT 'cells/mL', 'cells/mL', 'cell_density', id, 1, 1000000 "
                    "FROM units WHERE symbol = '10^6 cells/mL' "
                    "UNION ALL SELECT 'mmol/L', 'mmol/L', 'concentration', id, 1, 1 "
                    "FROM units WHERE symbol = 'mM'"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO units (symbol, name, unit_type) "
                    "VALUES ('U/L', 'units per litre', 'activity')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO unit_aliases (unit_id, alias) "
                    "SELECT id, 'mmol/l' FROM units WHERE symbol = 'mM'"
                )
            )
            reused = dict(
                connection.execute(
                    text("SELECT symbol, id FROM units WHERE symbol IN ('cells/mL', 'U/L')")
                ).all()
            )
            units, aliases = _counts(connection)

        upgrade = _alembic(target, "upgrade", UNITS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert "Unit 'mmol/L' converts to 'mM' by 1 and is kept in place of an alias" in (
            upgrade.stderr
        )
        with engine.connect() as connection:
            assert _resolved(connection) == {
                **EXPECTED,
                "mmol/L": ("mmol/L", "mM", Fraction(1)),
            }
            assert _counts(connection) == (units + 1, aliases)
            assert (
                dict(
                    connection.execute(
                        text("SELECT symbol, id FROM units WHERE symbol IN ('cells/mL', 'U/L')")
                    ).all()
                )
                == reused
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("statement", "refusal"),
    [
        (
            (
                "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                "conversion_factor_numerator, conversion_factor_denominator) "
                "SELECT 'mg/L', 'mg/L', 'concentration', id, 1, 1000000 FROM units "
                "WHERE symbol = 'g/L'"
            ),
            "Existing unit 'mg/L'",
        ),
        (
            "INSERT INTO units (symbol, name, unit_type) VALUES ('cells/mL', 'cells', 'count')",
            "Existing unit 'cells/mL'",
        ),
        (
            (
                "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                "conversion_factor_numerator, conversion_factor_denominator) "
                "SELECT 'U/L', 'U/L', 'activity', id, 1, 1 FROM units WHERE symbol = 'AU/mL'"
            ),
            "Existing unit 'U/L'",
        ),
        (
            "INSERT INTO units (symbol, name, unit_type) VALUES (' mg/L', 'mg/L', 'concentration')",
            "Unit ' mg/L' already claims the 'mg/L' spelling",
        ),
        (
            (
                "INSERT INTO unit_aliases (unit_id, alias) SELECT id, 'mg/L' FROM units "
                "WHERE symbol = 'g/L'"
            ),
            "Alias 'mg/L' already names unit",
        ),
        (
            (
                "INSERT INTO unit_aliases (unit_id, alias) SELECT id, 'mmol/L' FROM units "
                "WHERE symbol = 'mmol/L*hr'"
            ),
            "Alias 'mmol/L' already names another unit",
        ),
        (
            (
                "INSERT INTO units (symbol, name, unit_type) "
                "VALUES ('mmol/l', 'mmol/l', 'concentration')"
            ),
            "Unit 'mmol/l' already claims the 'mmol/l' spelling",
        ),
    ],
    ids=[
        "derived_factor",
        "derived_root",
        "root_converts",
        "padded_symbol",
        "alias_of_base",
        "alias_elsewhere",
        "alias_spelling_unit",
    ],
)
def test_a_spelling_the_catalogue_already_gives_another_meaning_refuses_the_upgrade(
    guarded_database, statement, refusal
):
    target = prepared_target(guarded_database, "analyser_units_conflict", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement))
            before = _counts(connection)

        upgrade = _alembic(target, "upgrade", UNITS_REVISION)
        assert upgrade.returncode != 0
        assert refusal in upgrade.stderr
        with engine.connect() as connection:
            assert _version(connection) == PREVIOUS_REVISION
            assert _counts(connection) == before
    finally:
        engine.dispose()
