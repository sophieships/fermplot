"""Gas declarations and molar RQ across upgrade, downgrade and re-upgrade."""

import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def test_upgrade_downgrade_and_reupgrade_keep_runs_and_molar_rq(guarded_database):
    parent = "sample_storage_ph_20261206_01"
    revision = "run_gas_sources_20261206"
    target = prepared_target(guarded_database, "run_gas_sources", parent)
    engine = create_engine(target.migration_database_url)
    ids = {"run": uuid4(), "other": uuid4(), "acquisition": uuid4()}
    declaration = text("""
        INSERT INTO run_gas_sources (run_id, workspace_id, declaration)
        SELECT id, workspace_id, cast(:declaration AS jsonb) FROM runs WHERE id = :target
    """)

    def source(run_id):
        binding = {"run_id": str(run_id), "acquisition_id": str(ids["acquisition"])}
        return json.dumps(
            {
                "gas": {
                    "lines": {
                        "air": {
                            "flow": {
                                "acquisition_selection": {
                                    "policy": "explicit_per_run:v1",
                                    "bindings": [binding],
                                }
                            }
                        }
                    }
                }
            }
        )

    try:
        with engine.begin() as db:
            db.execute(
                text("""
                INSERT INTO runs (id, workspace_id, name)
                SELECT :run, id, 'Gas migration' FROM workspaces ORDER BY slug LIMIT 1
            """),
                ids,
            )
            db.execute(
                text("""
                INSERT INTO runs (id, workspace_id, name)
                SELECT :other, workspace_id, 'Other run' FROM runs WHERE id = :run
            """),
                ids,
            )
            db.execute(
                text("""
                INSERT INTO acquisitions
                    (id, workspace_id, run_id, source_kind, native_origin, identity_status)
                SELECT :acquisition, workspace_id, id, 'timeseries',
                    jsonb_build_object('schema_version', 1, 'kind', 'source_relative'), 'recorded'
                FROM runs WHERE id = :run
            """),
                ids,
            )

        upgraded = _alembic(target, "upgrade", revision)
        assert upgraded.returncode == 0, upgraded.stderr
        with pytest.raises(IntegrityError), engine.begin() as db:
            db.execute(declaration, {"target": ids["other"], "declaration": source(ids["other"])})
        with engine.begin() as db:
            db.execute(declaration, {"target": ids["run"], "declaration": source(ids["run"])})
            db.execute(
                text("""
                INSERT INTO audit_logs (actor, action, target_type, target_id, workspace_id)
                SELECT 'migration test', 'create', 'run_gas_source', cast(id AS text), workspace_id
                FROM runs WHERE id = :run
            """),
                ids,
            )

        with engine.connect() as db:
            epoch = db.scalar(text("SELECT revision FROM scientific_catalog_epoch WHERE id = 1"))

        downgraded = _alembic(target, "downgrade", parent)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.connect() as db:
            assert db.scalar(text("SELECT name FROM runs WHERE id = :run"), ids) == "Gas migration"
            assert (
                db.scalar(
                    text("SELECT count(*) FROM audit_logs WHERE target_type = 'run_gas_source'")
                )
                == 0
            )

        upgraded = _alembic(target, "upgrade", revision)
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as db:
            assert (
                db.scalar(text("SELECT revision FROM scientific_catalog_epoch WHERE id = 1"))
                == epoch
            )
            assert db.scalar(text("SELECT count(*) FROM run_gas_sources")) == 0
            assert (
                db.execute(
                    text("""
                SELECT units.symbol FROM measurement_types
                JOIN units ON units.id = measurement_types.default_unit_id
                WHERE measurement_types.code = 'rq'
            """)
                ).scalar_one()
                == "mol/mol"
            )
    finally:
        engine.dispose()
