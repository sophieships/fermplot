"""Filtering the workspace ingestion list by origin and by who started each job."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.auth import DEV_PERSONA_HEADER
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, PERSONAS_BY_KEY
from app.main import app
from app.models.domain import CommandReceipt, DataSource, IngestionJob, Run, User

pytestmark = pytest.mark.integration

BASE = datetime(2026, 11, 1, tzinfo=timezone.utc)
ME = PERSONAS_BY_KEY["developer"]
TEAMMATE = PERSONAS_BY_KEY["workspace-administrator"]
OPEN = "&status=pending&status=running"
JOBS = (
    ("mine", ME, "ingestion_job", {"worker": {"kind": "ingest"}}, "running"),
    ("mine_assay", ME, "ingestion_job", {"worker": {"kind": "assay"}}, "pending"),
    ("mine_reupload", ME, "duplicate_ingestion_job", {"worker": {"kind": "reprocess"}}, "pending"),
    ("mine_done", ME, "ingestion_job", {"worker": {"kind": "ingest"}}, "completed"),
    ("unclaimed", None, None, {}, "running"),
    ("teammate", TEAMMATE, "ingestion_job", {"worker": {"kind": "ingest"}}, "running"),
    ("remap", ME, "ingestion_job", {"worker": {"kind": "remap_metric"}}, "pending"),
    ("reversal", ME, "ingestion_job", {"worker": {"kind": "reverse_remap"}}, "running"),
    ("acted", ME, "ingestion_job", {"worker": {"curation_action_id": str(uuid4())}}, "running"),
)


def _seed_jobs(db) -> dict[str, str]:
    db.get_one(User, TEAMMATE.id).display_name = ME.display_name
    run = Run(
        id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Origin run", status="completed"
    )
    db.add(run)
    db.flush()
    ids = {}
    for offset, (label, starter, receipt_kind, step_details, status) in enumerate(JOBS):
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
            step_details=step_details,
            actor=ME.display_name,
            completed_at=BASE if status == "completed" else None,
            created_at=BASE + timedelta(minutes=offset),
        )
        db.add(job)
        db.flush()
        if starter is not None:
            db.add(
                CommandReceipt(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    principal_id=starter.id,
                    principal_type="user",
                    operation="uploads.create",
                    idempotency_key=str(uuid4()),
                    request_hash="0" * 64,
                    status_code=202,
                    result_kind=receipt_kind,
                    result_id=job.id,
                )
            )
        ids[label] = str(job.id)
    db.commit()
    return ids


def test_the_upload_page_finds_only_the_open_uploads_the_caller_started(development_db):
    ids = _seed_jobs(development_db)

    with TestClient(app) as client:

        def listed(query: str, persona=ME) -> set[str]:
            response = client.get(
                f"/api/ingestions?limit=200{query}",
                headers={
                    DEV_PERSONA_HEADER: persona.key,
                    "X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID),
                },
            )
            assert response.status_code == 200, response.text
            return {job["id"] for job in response.json()["jobs"]}

        recovery = "&origin=upload&started_by_me=true" + OPEN
        assert listed(recovery) == {ids["mine"], ids["mine_assay"], ids["mine_reupload"]}
        assert listed(recovery, TEAMMATE) == {ids["teammate"]}
        assert listed("&origin=curation" + OPEN) == {ids["remap"], ids["reversal"], ids["acted"]}
        assert listed("&origin=upload" + OPEN) == {
            ids["mine"],
            ids["mine_assay"],
            ids["mine_reupload"],
            ids["unclaimed"],
            ids["teammate"],
        }
        assert client.get("/api/ingestions?origin=import").status_code == 422
        assert client.get("/api/ingestions?started_by_me=maybe").status_code == 422
