"""Revision curation_ident_20260903_01 backfills stable correction identities."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from app.db.test_database import reset_test_database

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "unit_ratios_20260903_01"
IDENTITY_REVISION = "curation_ident_20260903_01"


def _alembic(target, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.integration
def test_existing_actions_backfill_measurement_and_remap_identities(
    guarded_database,
):
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_curation_ident"
    )
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    live_primary_id = uuid4()
    live_secondary_id = uuid4()
    deleted_unresolved_id = uuid4()
    try:
        previous = _alembic(target, "upgrade", PREVIOUS_REVISION)
        assert previous.returncode == 0, previous.stderr
        with engine.begin() as connection:
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            metric_id = connection.execute(
                text(
                    """
                    INSERT INTO measurement_types (code, name, data_type)
                    VALUES (:code, 'Curation identity migration metric', 'numeric')
                    RETURNING id
                    """
                ),
                {"code": f"curation_ident_{uuid4().hex[:12]}"},
            ).scalar_one()
            run_id = connection.execute(
                text(
                    """
                    INSERT INTO runs (workspace_id, name)
                    VALUES (:workspace_id, 'Curation identity migration run')
                    RETURNING id
                    """
                ),
                {"workspace_id": workspace_id},
            ).scalar_one()
            source_id = connection.execute(
                text(
                    """
                    INSERT INTO data_sources
                        (workspace_id, run_id, source_type, source_name)
                    VALUES
                        (:workspace_id, :run_id, 'csv_upload', 'identity.csv')
                    RETURNING id
                    """
                ),
                {"workspace_id": workspace_id, "run_id": run_id},
            ).scalar_one()
            job_id = connection.execute(
                text(
                    """
                    INSERT INTO ingestion_jobs (data_source_id, status)
                    VALUES (:source_id, 'completed')
                    RETURNING id
                    """
                ),
                {"source_id": source_id},
            ).scalar_one()
            raw_id = connection.execute(
                text(
                    """
                    INSERT INTO measurements_raw
                        (job_id, data_source_id, row_index, column_name,
                         time_hours, ts_utc, value_numeric)
                    VALUES
                        (:job_id, :source_id, 4, 'Glucose (g/L)', 2.5,
                         '2026-09-03T12:00:00Z', 13.2)
                    RETURNING id
                    """
                ),
                {"job_id": job_id, "source_id": source_id},
            ).scalar_one()
            normalized_id = connection.execute(
                text(
                    """
                    INSERT INTO measurements_normalized
                        (raw_measurement_id, job_id, data_source_id,
                         measurement_type_id, time_hours, ts_utc, value_numeric)
                    VALUES
                        (:raw_id, :job_id, :source_id, :metric_id, 2.5,
                         '2026-09-03T12:00:00Z', 13.2)
                    RETURNING id
                    """
                ),
                {
                    "raw_id": raw_id,
                    "job_id": job_id,
                    "source_id": source_id,
                    "metric_id": metric_id,
                },
            ).scalar_one()
            connection.execute(
                text(
                    """
                    INSERT INTO measurements
                        (id, workspace_id, run_id, measurement_type_id,
                         time_hours, ts_utc, value_numeric,
                         normalized_measurement_id, ingestion_job_id)
                    VALUES
                        (:primary_id, :workspace_id, :run_id, :metric_id,
                         2.5, '2026-09-03T12:00:00Z', 13.2,
                         :normalized_id, :job_id),
                        (:secondary_id, :workspace_id, :run_id, :metric_id,
                         3.5, NULL, 14.1, NULL, NULL)
                    """
                ),
                {
                    "primary_id": live_primary_id,
                    "secondary_id": live_secondary_id,
                    "workspace_id": workspace_id,
                    "run_id": run_id,
                    "metric_id": metric_id,
                    "normalized_id": normalized_id,
                    "job_id": job_id,
                },
            )
            affected_ids = [
                str(live_primary_id),
                str(live_secondary_id),
                str(deleted_unresolved_id),
            ]
            action_id = connection.execute(
                text(
                    """
                    INSERT INTO curation_actions
                        (workspace_id, action_type, actor, affected_measurement_ids)
                    VALUES
                        (:workspace_id, 'mark_invalid', 'migration-test',
                         CAST(:affected_ids AS jsonb))
                    RETURNING id
                    """
                ),
                {
                    "workspace_id": workspace_id,
                    "affected_ids": json.dumps(affected_ids),
                },
            ).scalar_one()
            remap_action_id = connection.execute(
                text(
                    """
                    INSERT INTO curation_actions
                        (workspace_id, action_type, actor,
                         affected_measurement_ids, audit_target_metadata)
                    VALUES
                        (:workspace_id, 'remap_metric', 'migration-test', '[]'::jsonb,
                         CAST(:metadata AS jsonb))
                    RETURNING id
                    """
                ),
                {
                    "workspace_id": workspace_id,
                    "metadata": json.dumps(
                        {
                            "data_source_id": str(source_id),
                            "column_name": "Glucose (g/L)",
                        }
                    ),
                },
            ).scalar_one()

        upgraded = _alembic(target, "upgrade", IDENTITY_REVISION)
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            identities = connection.execute(
                text("SELECT target_identity FROM curation_actions WHERE id = :action_id"),
                {"action_id": action_id},
            ).scalar_one()
            remap_identity = connection.execute(
                text("SELECT target_identity FROM curation_actions WHERE id = :action_id"),
                {"action_id": remap_action_id},
            ).scalar_one()

        assert identities == [
            {
                "kind": "measurement",
                "primary": {
                    "data_source_id": str(source_id),
                    "row_index": 4,
                    "column_name": "Glucose (g/L)",
                },
                "secondary": {
                    "measurement_type_id": str(metric_id),
                    "ts_utc": "2026-09-03T12:00:00+00:00",
                },
            },
            {
                "kind": "measurement",
                "secondary": {
                    "measurement_type_id": str(metric_id),
                    "time_hours": 3.5,
                },
            },
            {"kind": "unresolved"},
        ]
        assert remap_identity == [
            {
                "kind": "column",
                "data_source_id": str(source_id),
                "column_name": "Glucose (g/L)",
            }
        ]
    finally:
        engine.dispose()
