"""Revision ph_au_units_20261027_01 adds pH, AU and L/min and fills unset canonical units."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "run_slice_20261023_01"
UNITS_REVISION = "ph_au_units_20261027_01"


def _metrics(connection) -> dict[str, tuple[str | None, int]]:
    rows = connection.execute(
        text(
            "SELECT mt.code, u.symbol, mt.current_version FROM measurement_types mt "
            "LEFT JOIN units u ON u.id = mt.default_unit_id ORDER BY mt.code"
        )
    )
    return {row.code: (row.symbol, row.current_version) for row in rows}


def _revisions(connection) -> list[tuple[str, int, str | None]]:
    rows = connection.execute(
        text(
            "SELECT mt.code, r.version, r.snapshot->>'default_unit_id' AS default_unit_id "
            "FROM metric_revisions r JOIN measurement_types mt ON mt.id = r.measurement_type_id "
            "ORDER BY mt.code, r.version"
        )
    )
    return [(row.code, row.version, row.default_unit_id) for row in rows]


def _roots(connection) -> dict[str, str | None]:
    rows = connection.execute(
        text(
            "SELECT u.symbol, base.symbol AS base FROM units u "
            "LEFT JOIN units base ON base.id = u.base_unit_id "
            "WHERE u.symbol IN ('pH', 'AU', 'L/min')"
        )
    )
    return {row.symbol: row.base for row in rows}


def _alias_target(connection, alias: str) -> str | None:
    return connection.execute(
        text(
            "SELECT u.symbol FROM unit_aliases a JOIN units u ON u.id = a.unit_id "
            "WHERE a.alias = :alias"
        ),
        {"alias": alias},
    ).scalar_one_or_none()


def test_unset_canonical_units_are_adopted_with_a_revision_and_others_are_kept(
    guarded_database,
):
    target = prepared_target(guarded_database, "ph_au_units", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO measurement_types (code, name, current_version, default_unit_id)
                    VALUES
                        ('ph', 'Acidity (pH)', 1, NULL),
                        ('od_600', 'Optical density (600nm)', 2, NULL),
                        ('airflow_lpm', 'Air flow rate', 1, NULL),
                        ('sampled_volume', 'Sampled volume', 3, NULL),
                        ('amino_acids', 'Amino acids concentration', 4,
                            (SELECT id FROM units WHERE symbol = 'g/L')),
                        ('amino_acids_delivered', 'Amino acids delivered', 1,
                            (SELECT id FROM units WHERE symbol = '1')),
                        ('glucose', 'Glucose concentration', 1, NULL)
                    """
                )
            )

        upgrade = _alembic(target, "upgrade", UNITS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert "amino_acids_delivered keeps its canonical unit '1'" in upgrade.stderr

        expected_metrics = {
            "airflow_lpm": ("L/min", 2),
            "amino_acids": ("g/L", 4),
            "amino_acids_delivered": ("1", 1),
            "glucose": (None, 1),
            "od_600": ("AU", 3),
            "ph": ("pH", 2),
            "sampled_volume": ("L", 4),
        }
        expected_revisions = [
            ("airflow_lpm", 1, None),
            ("od_600", 2, None),
            ("ph", 1, None),
            ("sampled_volume", 3, None),
        ]
        with engine.connect() as connection:
            assert _metrics(connection) == expected_metrics
            assert _revisions(connection) == expected_revisions
            assert _roots(connection) == {"pH": None, "AU": None, "L/min": None}
            assert _alias_target(connection, "OD") == "AU"

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", UNITS_REVISION)
        assert again.returncode == 0, again.stderr
        with engine.connect() as connection:
            assert _metrics(connection) == expected_metrics
            assert _revisions(connection) == expected_revisions
            assert _alias_target(connection, "OD") == "AU"
    finally:
        engine.dispose()


def test_an_existing_root_unit_is_reused(guarded_database):
    target = prepared_target(guarded_database, "ph_au_reuse", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            absorbance = connection.execute(
                text(
                    "INSERT INTO units (symbol, name, unit_type) "
                    "VALUES ('AU', 'absorbance', 'signal') RETURNING id"
                )
            ).scalar_one()
            connection.execute(
                text("INSERT INTO measurement_types (code, name) VALUES ('od_600', 'OD600')")
            )

        upgrade = _alembic(target, "upgrade", UNITS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM units WHERE symbol = 'AU'")
                ).scalar_one()
                == 1
            )
            assert (
                connection.execute(
                    text("SELECT default_unit_id FROM measurement_types WHERE code = 'od_600'")
                ).scalar_one()
                == absorbance
            )
            assert _alias_target(connection, "OD") == "AU"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("statement", "refusal"),
    [
        (
            (
                "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
                "conversion_factor_numerator, conversion_factor_denominator) "
                "SELECT 'pH', 'pH', 'dimensionless', id, 1, 1 FROM units WHERE symbol = '1'"
            ),
            "Existing unit 'pH'",
        ),
        (
            (
                "INSERT INTO unit_aliases (unit_id, alias) SELECT id, 'OD' FROM units "
                "WHERE symbol = '1'"
            ),
            "Alias 'OD' already names another unit",
        ),
        (
            (
                "INSERT INTO unit_aliases (unit_id, alias) SELECT id, 'AU' FROM units "
                "WHERE symbol = 'AU/mL'"
            ),
            "Alias 'AU' already names unit",
        ),
    ],
)
def test_a_spelling_the_catalogue_already_gives_another_meaning_refuses_the_upgrade(
    guarded_database, statement, refusal
):
    target = prepared_target(guarded_database, "ph_au_conflict", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement))
            connection.execute(
                text("INSERT INTO measurement_types (code, name) VALUES ('ph', 'Acidity (pH)')")
            )

        upgrade = _alembic(target, "upgrade", UNITS_REVISION)
        assert upgrade.returncode != 0
        assert refusal in upgrade.stderr
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == PREVIOUS_REVISION
            )
            assert _metrics(connection) == {"ph": (None, 1)}
    finally:
        engine.dispose()
