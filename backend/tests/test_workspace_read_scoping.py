"""PostgreSQL-backed isolation coverage for workspace-owned read routes."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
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
    AssayResult,
    CurationAction,
    DataSource,
    DerivedMetric,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    UploadedFile,
    Workspace,
)
from app.services.derived_metrics import DerivedMetricService

pytestmark = pytest.mark.core


def _seed_workspace_read_rows(database_url: str) -> dict[str, str]:
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            quarantine = db.scalar(select(Workspace).where(Workspace.status == "quarantined"))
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
            quarantine_file = UploadedFile(
                id=uuid4(),
                workspace_id=quarantine.id,
                filename="quarantine.csv",
                file_size=0,
                status="completed",
            )
            metric = MeasurementType(
                id=uuid4(),
                code="workspace_read_test",
                name="Workspace Read Test",
                current_version=1,
            )
            db.add_all(
                [
                    sandbox_run,
                    company_run,
                    quarantine_run,
                    sandbox_file,
                    company_file,
                    quarantine_file,
                    metric,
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
            quarantine_source = DataSource(
                id=uuid4(),
                workspace_id=quarantine.id,
                run_id=quarantine_run.id,
                uploaded_file_id=quarantine_file.id,
                source_type="csv_upload",
                source_name="quarantine.csv",
            )
            db.add_all([sandbox_source, company_source, quarantine_source])
            db.flush()

            bundles: dict[str, dict[str, object]] = {}
            bundle_inputs = {
                "sandbox": (
                    DEVELOPMENT_SANDBOX_ID,
                    sandbox_run,
                    sandbox_file,
                    sandbox_source,
                ),
                "company": (
                    COMPANY_HISTORY_ID,
                    company_run,
                    company_file,
                    company_source,
                ),
                "quarantine": (
                    quarantine.id,
                    quarantine_run,
                    quarantine_file,
                    quarantine_source,
                ),
            }
            for label, (workspace_id, run, uploaded_file, source) in bundle_inputs.items():
                job = IngestionJob(
                    id=uuid4(),
                    data_source_id=source.id,
                    status="completed",
                    completed_at=datetime.now(timezone.utc),
                )
                mapping = MetricMapping(
                    id=uuid4(),
                    data_source_id=source.id,
                    column_name=f"{label} signal",
                    measurement_type_id=metric.id,
                    resolution_method="manual",
                    confidence=100,
                    is_confirmed=True,
                )
                sample = Sample(
                    id=uuid4(),
                    run_id=run.id,
                    data_source_id=source.id,
                    sample_code=f"{label.upper()}-SAMPLE",
                    sample_time_hours=1.0,
                )
                event = RunEvent(
                    id=uuid4(),
                    run_id=run.id,
                    event_type="inoculation",
                    time_source="manual",
                )
                analysis = AnalysisRun(
                    id=uuid4(),
                    workspace_id=workspace_id,
                    uploaded_file_id=uploaded_file.id,
                    run_id=run.id,
                    analysis_type="summary",
                    method_version="test-v1",
                    quality_filter=["good", "suspect"],
                    status="completed",
                )
                db.add_all([job, mapping, sample, event, analysis])
                db.flush()

                raw = MeasurementRaw(
                    id=uuid4(),
                    job_id=job.id,
                    data_source_id=source.id,
                    row_index=0,
                    column_name=mapping.column_name,
                    time_raw="1",
                    time_hours=1.0,
                    value_raw="1.5",
                    value_numeric=1.5,
                )
                measurement = Measurement(
                    id=uuid4(),
                    workspace_id=workspace_id,
                    file_id=uploaded_file.id,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=1.0,
                    quality="good",
                    measurement_metadata={
                        "variable_name": "workspace_read_test",
                        "variable_display_name": "Workspace Read Test",
                    },
                    value_numeric=1.5,
                )
                phase = ProcessPhase(
                    id=uuid4(),
                    run_id=run.id,
                    phase_type="production",
                    start_event_id=event.id,
                    start_time_hours=1.0,
                )
                assay = AssayResult(
                    id=uuid4(),
                    sample_id=sample.id,
                    run_id=run.id,
                    data_source_id=source.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    value_numeric=1.5,
                    quality="good",
                )
                curation = CurationAction(
                    id=uuid4(),
                    workspace_id=workspace_id,
                    action_type="mark_suspect",
                    status="applied",
                    actor="workspace-read-test",
                    reason="Verify workspace read isolation",
                    affected_measurement_ids=[str(measurement.id)],
                    audit_target_metadata={"run_ids": [str(run.id)]},
                )
                db.add_all([raw, measurement, phase, assay, curation])
                db.flush()
                analysis.input_measurement_ids = [str(measurement.id)]

                normalized = MeasurementNormalized(
                    id=uuid4(),
                    raw_measurement_id=raw.id,
                    job_id=job.id,
                    data_source_id=source.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    metric_mapping_id=mapping.id,
                    time_hours=1.0,
                    value_numeric=1.5,
                    original_value=1.5,
                    quality="good",
                )
                lineage_hash = DerivedMetricService().current_lineage_hash(
                    db,
                    run_id=run.id,
                )
                derived = DerivedMetric(
                    id=uuid4(),
                    run_id=run.id,
                    analysis_run_id=analysis.id,
                    result_type="summary",
                    variable_code=metric.code,
                    variable_display_name=metric.name,
                    method_version=analysis.method_version,
                    version=1,
                    lineage_hash=lineage_hash,
                    value_numeric=1.5,
                    quality_filter=["good", "suspect"],
                    input_measurement_ids=[str(measurement.id)],
                    stale=False,
                    created_by="workspace-read-test",
                )
                db.add_all([normalized, derived])
                bundles[label] = {
                    "job": job,
                    "mapping": mapping,
                    "sample": sample,
                    "event": event,
                    "phase": phase,
                    "analysis": analysis,
                    "raw": raw,
                    "measurement": measurement,
                    "normalized": normalized,
                    "assay": assay,
                    "derived": derived,
                    "curation": curation,
                }

            db.commit()

            return {
                "sandbox_run": str(sandbox_run.id),
                "company_run": str(company_run.id),
                "quarantine_run": str(quarantine_run.id),
                "sandbox_file": str(sandbox_file.id),
                "company_file": str(company_file.id),
                "quarantine_file": str(quarantine_file.id),
                "sandbox_source": str(sandbox_source.id),
                "company_source": str(company_source.id),
                "quarantine_source": str(quarantine_source.id),
                **{
                    f"{label}_{name}": str(record.id)
                    for label, bundle in bundles.items()
                    for name, record in bundle.items()
                },
            }
    finally:
        engine.dispose()


@pytest.mark.acceptance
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
            json={
                "series_representation": "acquisition-v1",
                "run_ids": [ids["sandbox_run"], ids["company_run"]],
            },
        )
        assert mixed_comparison.status_code == 404
        assert mixed_comparison.json()["detail"] == {"code": "comparison_runs_not_found"}
        assert ids["company_run"] not in mixed_comparison.text

        duplicate_comparison = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v1",
                "run_ids": [ids["sandbox_run"], ids["sandbox_run"]],
            },
        )
        assert duplicate_comparison.status_code == 422

        visible_export = client.get(f"/api/runs/{ids['sandbox_run']}/export?include=timeseries")
        assert visible_export.status_code == 200
        exported = zipfile.ZipFile(io.BytesIO(visible_export.content))
        assert exported.testzip() is None
        assert set(exported.namelist()) == {"manifest.json", "timeseries.csv"}
        exported_rows = exported.read("timeseries.csv").decode().splitlines()
        assert exported_rows[0].startswith("time_hours,variable_code")
        assert len(exported_rows) > 1

        visible_requests = {
            f"/api/runs/{ids['sandbox_run']}/data?series_representation=acquisition-v1": (
                "eligibility_exclusions",
                1,
            ),
            f"/api/runs/{ids['sandbox_run']}/events": ("total", 1),
            f"/api/runs/{ids['sandbox_run']}/phases": ("total", 1),
            f"/api/data/{ids['sandbox_file']}": ("variables", 1),
            f"/api/data/normalized?run_id={ids['sandbox_run']}": ("total", 1),
            f"/api/runs/{ids['sandbox_run']}/ingestions": ("jobs", 1),
            "/api/ingestions": ("jobs", 1),
            f"/api/runs/{ids['sandbox_run']}/metric-mappings": ("total", 1),
            f"/api/data-sources/{ids['sandbox_source']}/metric-mappings": (
                "total",
                1,
            ),
            f"/api/runs/{ids['sandbox_run']}/samples": ("total", 1),
            f"/api/runs/{ids['sandbox_run']}/assay-results": ("total", 1),
            f"/api/samples/{ids['sandbox_sample']}/assay-results": ("total", 1),
            f"/api/runs/{ids['sandbox_run']}/derived-metrics": ("total", 1),
            f"/api/runs/{ids['sandbox_run']}/curation-actions": ("total", 1),
        }
        for path, (field, expected_size) in visible_requests.items():
            response = client.get(path)
            assert response.status_code == 200, (path, response.text)
            value = response.json()[field]
            assert (len(value) if isinstance(value, (dict, list)) else value) == expected_size, (
                path,
                response.text,
            )

        workspace_jobs = client.get("/api/ingestions").json()["jobs"]
        assert [(job["run_id"], job["run_name"], job["filename"]) for job in workspace_jobs] == [
            (ids["sandbox_run"], "Sandbox Visible Run", "sandbox.csv")
        ]
        filtered_jobs = client.get("/api/ingestions?status=completed&since=2000-01-01T00:00:00Z")
        unmatched_status = client.get("/api/ingestions?status=failed")
        assert filtered_jobs.status_code == 200, filtered_jobs.text
        assert len(filtered_jobs.json()["jobs"]) == 1
        assert unmatched_status.status_code == 200, unmatched_status.text
        assert unmatched_status.json() == {
            "jobs": [],
            "total": 0,
            "limit": 20,
            "offset": 0,
            "has_more": False,
        }

        activity = client.get("/api/activity")
        assert activity.status_code == 200, activity.text
        assert sum(day["runs"] for day in activity.json()["days"]) == 1
        assert sum(day["ingestions"] for day in activity.json()["days"]) == 1

        scoped_run_data = client.get(
            f"/api/runs/{ids['sandbox_run']}/data?series_representation=acquisition-v1"
        ).json()
        scoped_file_data = client.get(f"/api/data/{ids['sandbox_file']}").json()
        scoped_comparison = client.post(
            "/api/runs/compare",
            json={"series_representation": "acquisition-v1", "run_ids": [ids["sandbox_run"]]},
        )
        scoped_derived = client.get(f"/api/runs/{ids['sandbox_run']}/derived-metrics").json()
        assert scoped_run_data["variables"] == []
        assert scoped_run_data["eligibility_exclusions"][0]["run_id"] == ids["sandbox_run"]
        assert scoped_run_data["eligibility_exclusions"][0]["count"] == 1
        assert scoped_file_data["variables"][0]["values"] == [1.5]
        assert scoped_comparison.status_code == 200
        assert scoped_comparison.json()["series"] == []
        assert scoped_comparison.json()["eligibility_exclusions"][0]["count"] == 1
        assert scoped_derived["metrics"][0]["stale"] is False

        visible_job = client.get(f"/api/ingestions/{ids['sandbox_job']}")
        visible_sample = client.get(f"/api/samples/{ids['sandbox_sample']}")
        visible_analysis = client.get(f"/api/analysis-runs/{ids['sandbox_analysis']}")
        assert visible_job.status_code == 200
        assert visible_sample.status_code == 200
        assert visible_analysis.status_code == 200

        hidden_requests = {
            f"/api/data/{ids['company_file']}",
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
            f"/api/runs/{ids['company_run']}/data?series_representation=acquisition-v1",
            f"/api/runs/{ids['company_run']}/events",
            f"/api/runs/{ids['company_run']}/phases",
            f"/api/runs/{ids['company_run']}/export",
        }
        for path in hidden_requests:
            response = client.get(path)
            assert response.status_code == 404, (path, response.text)
            assert response.json()["detail"] == {"code": "not_found"}, (
                path,
                response.text,
            )

        unknown_id = uuid4()
        hidden_unknown_pairs = [
            (
                f"/api/data/{ids['company_file']}",
                f"/api/data/{unknown_id}",
            ),
            (
                f"/api/ingestions/{ids['company_job']}",
                f"/api/ingestions/{unknown_id}",
            ),
            (
                f"/api/data-sources/{ids['company_source']}/metric-mappings",
                f"/api/data-sources/{unknown_id}/metric-mappings",
            ),
            (
                f"/api/samples/{ids['company_sample']}",
                f"/api/samples/{unknown_id}",
            ),
            (
                f"/api/analysis-runs/{ids['company_analysis']}",
                f"/api/analysis-runs/{unknown_id}",
            ),
        ]
        for hidden_path, unknown_path in hidden_unknown_pairs:
            hidden_response = client.get(hidden_path)
            unknown_response = client.get(unknown_path)
            assert hidden_response.status_code == unknown_response.status_code == 404
            assert (
                hidden_response.json()
                == unknown_response.json()
                == {"detail": {"code": "not_found"}}
            )

        analyses = client.get("/api/analysis-runs")
        assert analyses.status_code == 200
        assert analyses.json()["total"] == 1
        assert [analysis["id"] for analysis in analyses.json()["analysis_runs"]] == [
            ids["sandbox_analysis"]
        ]

        platform_surface = client.get("/api/audit-logs")
        assert platform_surface.status_code == 403

        company_headers = {"X-Dev-Persona": "company-scientist"}
        company_runs = client.get("/api/runs", headers=company_headers)
        sandbox_from_company = client.get(
            f"/api/runs/{ids['sandbox_run']}",
            headers=company_headers,
        )
        assert company_runs.status_code == 200
        assert [run["id"] for run in company_runs.json()["runs"]] == [ids["company_run"]]
        assert sandbox_from_company.status_code == 404
        company_visible_requests = {
            f"/api/runs/{ids['company_run']}/data?series_representation=acquisition-v1": (
                "eligibility_exclusions",
                1,
            ),
            f"/api/runs/{ids['company_run']}/events": ("total", 1),
            f"/api/runs/{ids['company_run']}/phases": ("total", 1),
            f"/api/data/{ids['company_file']}": ("variables", 1),
            f"/api/data/normalized?run_id={ids['company_run']}": ("total", 1),
            f"/api/runs/{ids['company_run']}/ingestions": ("jobs", 1),
            "/api/ingestions": ("jobs", 1),
            f"/api/runs/{ids['company_run']}/metric-mappings": ("total", 1),
            f"/api/data-sources/{ids['company_source']}/metric-mappings": (
                "total",
                1,
            ),
            f"/api/runs/{ids['company_run']}/samples": ("total", 1),
            f"/api/runs/{ids['company_run']}/assay-results": ("total", 1),
            f"/api/samples/{ids['company_sample']}/assay-results": ("total", 1),
            f"/api/runs/{ids['company_run']}/derived-metrics": ("total", 1),
            f"/api/runs/{ids['company_run']}/curation-actions": ("total", 1),
        }
        for path, (field, expected_size) in company_visible_requests.items():
            response = client.get(path, headers=company_headers)
            assert response.status_code == 200, (path, response.text)
            value = response.json()[field]
            assert (len(value) if isinstance(value, (dict, list)) else value) == expected_size, (
                path,
                response.text,
            )
        for path in (
            f"/api/ingestions/{ids['company_job']}",
            f"/api/samples/{ids['company_sample']}",
            f"/api/analysis-runs/{ids['company_analysis']}",
        ):
            response = client.get(path, headers=company_headers)
            assert response.status_code == 200, (path, response.text)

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
        assert ambiguous_admin.json()["detail"] == {"code": "workspace_context_required"}
        assert quarantine_run.status_code == 404

        quarantine_requests = {
            f"/api/data/{ids['quarantine_file']}",
            f"/api/data/normalized?run_id={ids['quarantine_run']}",
            f"/api/runs/{ids['quarantine_run']}/ingestions",
            f"/api/ingestions/{ids['quarantine_job']}",
            f"/api/runs/{ids['quarantine_run']}/metric-mappings",
            f"/api/data-sources/{ids['quarantine_source']}/metric-mappings",
            f"/api/runs/{ids['quarantine_run']}/samples",
            f"/api/samples/{ids['quarantine_sample']}",
            f"/api/runs/{ids['quarantine_run']}/assay-results",
            f"/api/samples/{ids['quarantine_sample']}/assay-results",
            f"/api/analysis-runs/{ids['quarantine_analysis']}",
            f"/api/runs/{ids['quarantine_run']}/derived-metrics",
            f"/api/runs/{ids['quarantine_run']}/curation-actions",
            f"/api/runs/{ids['quarantine_run']}/data?series_representation=acquisition-v1",
            f"/api/runs/{ids['quarantine_run']}/events",
            f"/api/runs/{ids['quarantine_run']}/phases",
        }
        for path in quarantine_requests:
            response = client.get(path, headers=admin_headers)
            assert response.status_code == 404, (path, response.text)
            assert response.json()["detail"] == {"code": "not_found"}, (
                path,
                response.text,
            )

        monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "false")
        legacy_duplicate_comparison = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v1",
                "run_ids": [ids["sandbox_run"], ids["sandbox_run"]],
            },
        )
        assert legacy_duplicate_comparison.status_code == 200
        assert [run["id"] for run in legacy_duplicate_comparison.json()["runs"]] == [
            ids["sandbox_run"]
        ]
        legacy_missing_id = str(uuid4())
        legacy_missing_comparison = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v1",
                "run_ids": [ids["sandbox_run"], legacy_missing_id],
            },
        )
        assert legacy_missing_comparison.status_code == 404
        assert legacy_missing_comparison.json()["detail"] == {
            "message": "Run not found",
            "run_ids": [legacy_missing_id],
        }
