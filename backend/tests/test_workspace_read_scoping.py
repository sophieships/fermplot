"""PostgreSQL-backed isolation coverage for workspace-owned read routes."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.main import app
from app.models.domain import (
    AnalysisRun,
    DataSource,
    IngestionJob,
    Run,
    Sample,
    UploadedFile,
    Workspace,
)


def _seed_workspace_read_rows(database_url: str) -> dict[str, str]:
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            quarantine = db.scalar(
                select(Workspace).where(Workspace.status == "quarantined")
            )
            assert quarantine is not None

            sandbox_run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Sandbox Visible Run",
                status="completed",
            )
            company_run = Run(
                id=uuid4(),
                workspace_id=COMPANY_HISTORY_ID,
                name="Company Hidden Run",
                status="completed",
            )
            quarantine_run = Run(
                id=uuid4(),
                workspace_id=quarantine.id,
                name="Quarantine Hidden Run",
                status="completed",
            )
            sandbox_file = UploadedFile(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                filename="sandbox.csv",
                file_size=0,
                status="completed",
            )
            company_file = UploadedFile(
                id=uuid4(),
                workspace_id=COMPANY_HISTORY_ID,
                filename="company.csv",
                file_size=0,
                status="completed",
            )
            db.add_all(
                [
                    sandbox_run,
                    company_run,
                    quarantine_run,
                    sandbox_file,
                    company_file,
                ]
            )
            db.flush()

            sandbox_source = DataSource(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                run_id=sandbox_run.id,
                uploaded_file_id=sandbox_file.id,
                source_type="csv_upload",
                source_name="sandbox.csv",
            )
            company_source = DataSource(
                id=uuid4(),
                workspace_id=COMPANY_HISTORY_ID,
                run_id=company_run.id,
                uploaded_file_id=company_file.id,
                source_type="csv_upload",
                source_name="company.csv",
            )
            db.add_all([sandbox_source, company_source])
            db.flush()

            company_job = IngestionJob(
                id=uuid4(),
                data_source_id=company_source.id,
                status="completed",
            )
            company_sample = Sample(
                id=uuid4(),
                run_id=company_run.id,
                data_source_id=company_source.id,
                sample_code="COMPANY-SAMPLE",
            )
            sandbox_analysis = AnalysisRun(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                run_id=sandbox_run.id,
                analysis_type="summary",
                method_version="test-v1",
                status="completed",
            )
            company_analysis = AnalysisRun(
                id=uuid4(),
                workspace_id=COMPANY_HISTORY_ID,
                run_id=company_run.id,
                analysis_type="summary",
                method_version="test-v1",
                status="completed",
            )
            db.add_all(
                [
                    company_job,
                    company_sample,
                    sandbox_analysis,
                    company_analysis,
                ]
            )
            db.commit()

            return {
                "sandbox_run": str(sandbox_run.id),
                "company_run": str(company_run.id),
                "quarantine_run": str(quarantine_run.id),
                "sandbox_file": str(sandbox_file.id),
                "company_file": str(company_file.id),
                "company_source": str(company_source.id),
                "company_job": str(company_job.id),
                "company_sample": str(company_sample.id),
                "company_analysis": str(company_analysis.id),
            }
    finally:
        engine.dispose()


@pytest.mark.integration
def test_workspace_read_routes_do_not_enumerate_other_workspaces(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    ids = _seed_workspace_read_rows(guarded_database.database_url)

    with TestClient(app) as client:
        run_list = client.get("/api/runs")
        assert run_list.status_code == 200
        assert run_list.json()["total"] == 1
        assert [run["id"] for run in run_list.json()["runs"]] == [ids["sandbox_run"]]

        visible_run = client.get(f"/api/runs/{ids['sandbox_run']}")
        hidden_run = client.get(f"/api/runs/{ids['company_run']}")
        unknown_run = client.get(f"/api/runs/{uuid4()}")
        assert visible_run.status_code == 200
        assert hidden_run.status_code == unknown_run.status_code == 404
        assert hidden_run.json() == unknown_run.json()

        mixed_comparison = client.post(
            "/api/runs/compare",
            json={"run_ids": [ids["sandbox_run"], ids["company_run"]]},
        )
        assert mixed_comparison.status_code == 404
        assert mixed_comparison.json()["detail"] == {
            "code": "comparison_runs_not_found"
        }
        assert ids["company_run"] not in mixed_comparison.text

        duplicate_comparison = client.post(
            "/api/runs/compare",
            json={"run_ids": [ids["sandbox_run"], ids["sandbox_run"]]},
        )
        assert duplicate_comparison.status_code == 422

        hidden_requests = [
            f"/api/data/{ids['company_file']}",
            f"/api/data/{ids['company_file']}/interpolated",
            f"/api/data/normalized?run_id={ids['company_run']}",
            f"/api/runs/{ids['company_run']}/ingestions",
            f"/api/ingestions/{ids['company_job']}",
            f"/api/runs/{ids['company_run']}/metric-mappings",
            f"/api/data-sources/{ids['company_source']}/metric-mappings",
            f"/api/runs/{ids['company_run']}/samples",
            f"/api/samples/{ids['company_sample']}",
            f"/api/runs/{ids['company_run']}/assay-results",
            f"/api/samples/{ids['company_sample']}/assay-results",
            f"/api/analysis-runs/{ids['company_analysis']}",
            f"/api/runs/{ids['company_run']}/derived-metrics",
            f"/api/runs/{ids['company_run']}/curation-actions",
        ]
        for path in hidden_requests:
            response = client.get(path)
            assert response.status_code == 404, (path, response.text)

        analyses = client.get("/api/analysis-runs")
        assert analyses.status_code == 200
        assert analyses.json()["total"] == 1

        platform_surface = client.get("/api/audit-logs")
        assert platform_surface.status_code == 403

        company_headers = {"X-Dev-Persona": "company-scientist"}
        company_runs = client.get("/api/runs", headers=company_headers)
        sandbox_from_company = client.get(
            f"/api/runs/{ids['sandbox_run']}",
            headers=company_headers,
        )
        assert company_runs.status_code == 200
        assert [run["id"] for run in company_runs.json()["runs"]] == [
            ids["company_run"]
        ]
        assert sandbox_from_company.status_code == 404

        admin_headers = {
            "X-Dev-Persona": "workspace-administrator",
            "X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID),
        }
        admin_global_audit = client.get(
            "/api/audit-logs",
            headers={"X-Dev-Persona": "workspace-administrator"},
        )
        ambiguous_admin = client.get(
            "/api/runs",
            headers={"X-Dev-Persona": "workspace-administrator"},
        )
        quarantine_run = client.get(
            f"/api/runs/{ids['quarantine_run']}",
            headers=admin_headers,
        )
        assert admin_global_audit.status_code == 200
        assert ambiguous_admin.status_code == 409
        assert ambiguous_admin.json()["detail"] == {
            "code": "workspace_context_required"
        }
        assert quarantine_run.status_code == 404
