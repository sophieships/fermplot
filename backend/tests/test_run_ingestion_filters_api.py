"""Filtering a run's ingestion jobs by status and kind, so a page finds its open reversal."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import DataSource, IngestionJob, Run

pytestmark = pytest.mark.integration

BASE = datetime(2026, 11, 1, tzinfo=timezone.utc)
JOBS = (
    ("ingest", "ingest", "running"),
    ("old_reversal", "reverse_remap", "completed"),
    ("open_reversal", "reverse_remap", "pending"),
    ("remap", "remap_metric", "pending"),
)


def _seed_jobs(db) -> dict[str, str]:
    run = Run(
        id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Filter run", status="completed"
    )
    db.add(run)
    db.flush()
    ids = {"run": str(run.id)}
    for offset, (label, kind, status) in enumerate(JOBS):
        source = DataSource(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            run_id=run.id,
            source_type="csv_upload",
            source_name=f"{label}.csv",
        )
        db.add(source)
        db.flush()
        job = IngestionJob(
            id=uuid4(),
            data_source_id=source.id,
            status=status,
            step_details={"worker": {"kind": kind}},
            completed_at=BASE if status == "completed" else None,
            created_at=BASE + timedelta(minutes=offset),
        )
        db.add(job)
        ids[label] = str(job.id)
    db.commit()
    return ids


def test_a_run_lists_only_the_jobs_of_the_asked_status_and_kind(development_db):
    ids = _seed_jobs(development_db)
    path = f"/api/runs/{ids['run']}/ingestions"

    with TestClient(app) as client:

        def listed(query: str) -> list[str]:
            response = client.get(f"{path}{query}")
            assert response.status_code == 200, response.text
            return [job["id"] for job in response.json()["jobs"]]

        assert listed("") == [
            ids["remap"],
            ids["open_reversal"],
            ids["old_reversal"],
            ids["ingest"],
        ]
        assert listed("?kind=reverse_remap&status=pending&status=running") == [ids["open_reversal"]]
        assert listed("?status=pending&status=running") == [
            ids["remap"],
            ids["open_reversal"],
            ids["ingest"],
        ]
        assert listed("?kind=reverse_remap") == [ids["open_reversal"], ids["old_reversal"]]
        assert client.get(f"{path}?kind=unknown").status_code == 422
