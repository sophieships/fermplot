"""A real retained execution publishes its job pointer and history atomically."""

from datetime import datetime, timezone
from time import sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditLog,
    MeasurementType,
    ResponseJob,
    ResponseJobAttempt,
    Run,
)
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.workers.response_control import (
    PUBLISHED,
    finalize_attempt,
)
from tests.response_fixtures import (
    _claim,
    _plan,
    _put_responses,
    _recompute,
    _spec,
    _versions,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("expire_before_final_fence", [False, True])
def test_real_retained_execution_publishes_job_pointer_and_history_atomically(
    responses, guarded_database, tmp_path, monkeypatch, expire_before_final_fence
):
    import hashlib
    import math
    from threading import Event

    from app.models.domain import (
        AnalysisResult,
        AnalysisRun,
        DataSource,
        ExperimentResponseResult,
        Measurement,
        RetainedStorageCapacity,
        ScientificStorageBudget,
        UploadedFile,
    )
    from app.workers.response_child import run_attempt
    from tests.scientific_read_fixtures import (
        establish_scientific_read_fixture,
        unavailable_condition,
    )

    client, engine, actor, catalogue = responses
    created = client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Retained study", "experiment_type": "optimization"},
    )
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(engine) as db:
        metric = db.get(MeasurementType, catalogue["metric_id"])
        run = Run(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            experiment_id=experiment_id,
            name="Retained run",
            origin_ts_utc=datetime(2026, 1, 1, tzinfo=timezone.utc),
            origin_kind="declared",
        )
        db.add(run)
        db.flush()
        for index, (value, quality) in enumerate(
            ((1.0, "good"), (3.0, "good"), (8.0, "bad"), (math.nan, "good"))
        ):
            db.add(
                Measurement(
                    id=uuid4(),
                    workspace_id=run.workspace_id,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=metric.current_version,
                    unit_id=catalogue["unit_id"],
                    time_hours=float(index),
                    value_numeric=value,
                    quality=quality,
                    value_condition=unavailable_condition(value),
                )
            )
        db.flush()
        establish_scientific_read_fixture(db, run_ids=[run.id])
        source = db.scalar(select(DataSource).where(DataSource.run_id == run.id))
        path = tmp_path / str(source.id) / "input.csv"
        path.parent.mkdir()
        path.write_bytes(b"synthetic fixture source: 1,3,8,NaN\n")
        uploaded = UploadedFile(
            id=uuid4(),
            workspace_id=run.workspace_id,
            filename="input.csv",
            file_path=f"{source.id}/input.csv",
            file_size=path.stat().st_size,
        )
        db.add(uploaded)
        db.flush()
        source.uploaded_file_id = uploaded.id
        source.checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        digest = hashlib.sha256(
            b"Synthetic test quota, not production capacity approval"
        ).hexdigest()
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest=digest,
            )
        )
        db.add(
            ScientificStorageBudget(
                workspace_id=run.workspace_id,
                retained_limit_bytes=64 * 1024**2,
                accounted_bytes=0,
                reserved_bytes=0,
                measurement_digest=digest,
            )
        )
        db.commit()
        run_id = run.id
    with Session(engine) as db:
        registration, report = register_pilot_plan(
            db,
            plan=_plan(db, catalogue, source_unit_ids=[catalogue["unit_id"]]),
            operator="test-operator",
            activate=True,
        )
        assert report["ready"], report["issues"]
        db.commit()
        registration_id = registration.id
    spec = {**_spec(catalogue, "sample_mean:v1")}
    assert (
        _put_responses(
            client,
            experiment_id,
            {"responses": [{"label": "Mean", "position": 1, "is_primary": True, "spec": spec}]},
        ).status_code
        == 200
    )
    version = _versions(client, experiment_id)["Mean"]["active_spec"]
    admitted = _recompute(
        client, experiment_id, {"run_ids": [str(run_id)], "spec_version_ids": [version["id"]]}
    )
    assert admitted.status_code == 202, admitted.text
    with Session(engine) as db:
        claimed = _claim(
            db,
            lease_seconds=120,
            wall_deadline_seconds=4 if expire_before_final_fence else 600,
            sql_deadline_seconds=3 if expire_before_final_fence else 300,
        )
    if expire_before_final_fence:
        from app.workers import response_control

        original_credential_check = response_control.assert_command_credential_current

        def cross_deadline(actor):
            sleep(
                max(0, (claimed.wall_deadline_at - datetime.now(timezone.utc)).total_seconds())
                + 0.1
            )
            original_credential_check(actor)

        monkeypatch.setattr(response_control, "assert_command_credential_current", cross_deadline)
    outcome = run_attempt(
        claimed,
        database_url=guarded_database.database_url,
        storage_root=tmp_path,
        max_retained_bytes=8 * 1024**2,
        stop=Event(),
    )
    if expire_before_final_fence:
        assert outcome == {
            "outcome": "failed",
            "code": "publication_fence_failed",
            "transient": False,
        }
        with Session(engine) as db:
            job = db.get(ResponseJob, claimed.job_id)
            assert job.state == "running" and job.analysis_run_id is None
            assert db.query(AnalysisRun).filter_by(analysis_type="scientific_scalar").count() == 0
            assert db.query(ExperimentResponseResult).count() == 0
            assert db.get(ResponseJobAttempt, claimed.attempt_id).finished_at is None
        return
    assert outcome == {"outcome": "published", "pointer_advanced": True}
    with Session(engine) as db:
        job = db.get(ResponseJob, claimed.job_id)
        assert job.state == "succeeded" and job.analysis_run_id and job.analysis_result_id
        execution = db.get(AnalysisRun, job.analysis_run_id)
        result = db.get(AnalysisResult, job.analysis_result_id)
        assert (
            execution.analysis_type == "scientific_scalar"
            and execution.input_manifest_id is not None
        )
        assert result.scalar_outputs["value"] == 2
        pointer = db.query(ExperimentResponseResult).filter_by(job_id=job.id).one()
        assert (pointer.spec_version, pointer.analysis_run_id, pointer.input_manifest_id) == (
            1,
            execution.id,
            execution.input_manifest_id,
        )
        assert pointer.plan_registration_id == registration_id and pointer.run_data_revision == 0
        attempt = db.get(ResponseJobAttempt, claimed.attempt_id)
        assert attempt.terminal_reason == PUBLISHED and attempt.finished_at is not None
        assert attempt.released_at is None and attempt.exit_confirmed_at is None
        audits = (
            db.query(AuditLog).filter(AuditLog.target_id.in_([str(job.id), str(run_id)])).count()
        )
        assert audits >= 2
        assert (
            finalize_attempt(
                db,
                job_id=job.id,
                attempt_id=attempt.id,
                token=claimed.token,
                code=PUBLISHED,
                exit_confirmed=True,
                backend_confirmed=True,
                actor_name="test",
            )
            == "succeeded"
        )
        db.commit()
        assert db.get(ResponseJobAttempt, claimed.attempt_id).released_at is not None
        execution_id = execution.id
    detail = client.get(f"/api/response-jobs/{claimed.job_id}").json()
    assert detail["state"] == "succeeded" and detail["result"]["analysis_run_id"] == str(
        execution_id
    )
    listed = client.get("/api/analysis-runs", params={"limit": 10})
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()["analysis_runs"]] == [str(execution_id)]
    published = client.get(f"/api/analysis-runs/{execution_id}")
    assert published.status_code == 200, published.text
    assert published.json()["results"][0]["warnings"] == []
    again = run_attempt(
        claimed,
        database_url=guarded_database.database_url,
        storage_root=tmp_path,
        max_retained_bytes=8 * 1024**2,
        stop=Event(),
    )
    assert again == {"outcome": "failed", "code": "cancelled", "transient": False}
