"""Database enforcement of acquisition ownership in gas declarations."""

import json
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


def test_gas_declarations_bind_only_acquisitions_from_their_run(migrated_engine):
    engine = migrated_engine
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

    with engine.begin() as db:
        db.execute(
            text("""
            INSERT INTO runs (id, workspace_id, name)
            SELECT :run, id, 'Gas run' FROM workspaces ORDER BY slug LIMIT 1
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

    with pytest.raises(IntegrityError), engine.begin() as db:
        db.execute(declaration, {"target": ids["other"], "declaration": source(ids["other"])})
    with engine.begin() as db:
        db.execute(declaration, {"target": ids["run"], "declaration": source(ids["run"])})
        db.execute(
            text("""
            INSERT INTO audit_logs (actor, action, target_type, target_id, workspace_id)
            SELECT 'tester', 'create', 'run_gas_source', cast(id AS text), workspace_id
            FROM runs WHERE id = :run
        """),
            ids,
        )
