"""Integration coverage for metric revision migration upgrade and downgrade."""

from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _alembic_config(db_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config


@pytest.mark.integration
def test_metric_versioning_baseline_upgrade_and_downgrade(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should include metric revisions in the v0.1 baseline."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.downgrade(_alembic_config(db_url), "base")
        command.upgrade(_alembic_config(db_url), "head")

        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO measurement_types (id, code, name, data_type)
                    VALUES (:id, :code, :name, :data_type)
                    """
                ),
                {
                    "id": str(uuid4()),
                    "code": "test_metric",
                    "name": "Test Metric",
                    "data_type": "numeric",
                },
            )

        inspector = inspect(engine)
        measurement_type_columns = {
            column["name"] for column in inspector.get_columns("measurement_types")
        }
        metric_revision_columns = {
            column["name"] for column in inspector.get_columns("metric_revisions")
        }
        metric_revision_constraints = {
            constraint["name"]
            for constraint in inspector.get_unique_constraints("metric_revisions")
        }

        assert "current_version" in measurement_type_columns
        assert {
            "id",
            "measurement_type_id",
            "version",
            "changed_by",
            "changed_at",
            "snapshot",
            "change_note",
        }.issubset(metric_revision_columns)
        assert "uq_metric_revisions_measurement_type_version" in metric_revision_constraints

        with engine.connect() as conn:
            versions = (
                conn.execute(
                    text("SELECT current_version FROM measurement_types WHERE code = :code"),
                    {"code": "test_metric"},
                )
                .scalars()
                .all()
            )

        assert versions == [1]

        command.downgrade(_alembic_config(db_url), "base")

        downgraded_inspector = inspect(engine)
        assert "metric_revisions" not in downgraded_inspector.get_table_names()
        assert "measurement_types" not in downgraded_inspector.get_table_names()
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.mark.integration
def test_measurement_lineage_baseline_upgrade_and_downgrade(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should include nullable metric-version lineage columns in the baseline."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.downgrade(_alembic_config(db_url), "base")
        command.upgrade(_alembic_config(db_url), "head")

        inspector = inspect(engine)
        normalized_columns = {
            column["name"]: column for column in inspector.get_columns("measurements_normalized")
        }
        curated_columns = {
            column["name"]: column for column in inspector.get_columns("measurements")
        }

        assert "measurement_type_version" in normalized_columns
        assert "measurement_type_version" in curated_columns
        assert normalized_columns["measurement_type_version"]["nullable"] is True
        assert curated_columns["measurement_type_version"]["nullable"] is True

        command.downgrade(_alembic_config(db_url), "base")

        downgraded_inspector = inspect(engine)
        assert "measurements_normalized" not in downgraded_inspector.get_table_names()
        assert "measurements" not in downgraded_inspector.get_table_names()
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.mark.integration
def test_corpus_ledger_metric_policy_is_reversible(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Corpus ledger schema changes must not mutate the global metric catalog."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)
    config = _alembic_config(db_url)

    try:
        command.downgrade(config, "0011_run_discovery_indexes")
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO measurement_types (
                        id, code, name, data_type, is_active
                    )
                    VALUES
                        (:ph_id, 'ph_online', 'Legacy online pH', 'numeric', true),
                        (:do_id, 'do_percent', 'Legacy DO percent', 'numeric', false)
                    """
                ),
                {"ph_id": str(uuid4()), "do_id": str(uuid4())},
            )

        def activity():
            with engine.connect() as connection:
                return dict(
                    connection.execute(
                        text(
                            """
                            SELECT code, is_active
                            FROM measurement_types
                            WHERE code IN ('ph_online', 'do_percent')
                            ORDER BY code
                            """
                        )
                    ).all()
                )

        expected = {"do_percent": False, "ph_online": True}
        assert activity() == expected
        command.upgrade(config, "0012_corpus_load_ledger")
        assert activity() == {"do_percent": False, "ph_online": False}
        command.downgrade(config, "0011_run_discovery_indexes")
        assert activity() == expected
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
