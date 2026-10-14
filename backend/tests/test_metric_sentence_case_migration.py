"""Revision metric_sentence_case_20261014_01: seeded Title Case metric names become sentence case."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

PREVIOUS_REVISION = "admin_audit_targets_20261011_01"
RENAME_REVISION = "metric_sentence_case_20261014_01"


def _metrics(connection) -> dict[str, tuple[str, int]]:
    rows = connection.execute(
        text("SELECT code, name, current_version FROM measurement_types ORDER BY code")
    )
    return {row.code: (row.name, row.current_version) for row in rows}


@pytest.mark.integration
def test_only_metrics_still_carrying_their_seed_name_are_renamed_and_downgrade_restores_them(
    guarded_database,
):
    target = prepared_target(guarded_database, "metric_names", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO measurement_types (code, name, current_version) VALUES
                        ('do', 'Dissolved Oxygen', 3),
                        ('ph', 'Acidity (pH)', 1),
                        ('co2_percent', 'CO2 Off-gas', 1),
                        ('glucose', 'Glucose', 2),
                        ('site_dcw', 'Dry Cell Weight', 1)
                    """
                )
            )

        upgrade = _alembic(target, "upgrade", RENAME_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert _metrics(connection) == {
                "co2_percent": ("CO2 off-gas", 1),
                "do": ("Dissolved oxygen", 3),
                "glucose": ("Glucose", 2),
                "ph": ("Acidity (pH)", 1),
                "site_dcw": ("Dry Cell Weight", 1),
            }

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            assert _metrics(connection) == {
                "co2_percent": ("CO2 Off-gas", 1),
                "do": ("Dissolved Oxygen", 3),
                "glucose": ("Glucose", 2),
                "ph": ("Acidity (pH)", 1),
                "site_dcw": ("Dry Cell Weight", 1),
            }
    finally:
        engine.dispose()
