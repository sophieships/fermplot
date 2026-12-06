"""Prepare a published retained result for matrix, summary and completion reads."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.db.database import scientific_read_session
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import ExperimentResponseResult, ResponseJob
from app.schemas.prepared_study import PreparedSelection
from app.schemas.study_summary import SummaryOptions
from app.services import prepared_study
from app.services import retained_execution as execution
from app.services import retained_publication as publishing
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.study_summary import read_study_summary
from tests.response_fixtures import _etag, _put_responses, _recompute, _versions
from tests.retained_execution_fixtures import prepare, publish


@pytest.fixture
def retained_matrix(scalar_fixture, monkeypatch):
    fixture = scalar_fixture
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    with Session(fixture.engine) as db:
        registration, _ = register_pilot_plan(
            db, plan=fixture.plan, operator="Synthetic matrix test", activate=True
        )
        plan_id = registration.id
        db.commit()
    app.dependency_overrides[require_auth] = lambda: fixture.actor
    try:
        with TestClient(app) as client:
            created = client.post(
                "/api/experiments",
                json={"name": "Retained study", "experiment_type": "optimization"},
                headers={"Idempotency-Key": str(uuid4())},
            )
            assert created.status_code == 201, created.text
            experiment_id = UUID(created.json()["result"]["id"])
            bound = client.post(
                f"/api/experiments/{experiment_id}/runs",
                json={
                    "bindings": [
                        {
                            "run_id": str(fixture.run_id),
                            "unit": {"sample_role": "treatment", "block_label": "A"},
                        }
                    ]
                },
                headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
            )
            assert bound.status_code == 200, bound.text
            defined = _put_responses(
                client,
                experiment_id,
                {
                    "responses": [
                        {
                            "label": "Retained mean",
                            "position": 1,
                            "is_primary": True,
                            "spec": fixture.spec.model_dump(mode="json"),
                        }
                    ]
                },
            )
            assert defined.status_code == 200, defined.text
            version = _versions(client, experiment_id)["Retained mean"]["active_spec"]
            admitted = _recompute(
                client,
                experiment_id,
                {"run_ids": [str(fixture.run_id)], "spec_version_ids": [version["id"]]},
            )
            assert admitted.status_code == 202, admitted.text
    finally:
        app.dependency_overrides.clear()
    prepared, guard = prepare(fixture)
    published = publish(fixture, prepared, guard)
    with Session(fixture.engine) as db:
        job = db.scalars(
            select(ResponseJob).where(ResponseJob.experiment_id == experiment_id)
        ).one()
        db.add(
            ExperimentResponseResult(
                workspace_id=job.workspace_id,
                experiment_id=experiment_id,
                response_id=job.response_id,
                run_id=job.run_id,
                spec_version_id=job.spec_version_id,
                spec_version=version["version"],
                analysis_run_id=published.execution_id,
                analysis_result_id=published.result_id,
                input_manifest_id=published.manifest_id,
                job_id=job.id,
                method=job.method,
                implementation_digest=job.implementation_digest,
                run_data_revision=published.run_revision,
                catalogue_epoch=published.catalog_epoch,
                plan_registration_id=plan_id,
                plan_digest=job.plan_digest,
            )
        )
        db.commit()
    alternate = publish(fixture, *prepare(fixture))
    contested, contested_guard = prepare(fixture)
    app.dependency_overrides[require_auth] = lambda: fixture.actor
    try:
        with TestClient(app) as client:
            other = client.post(
                "/api/experiments",
                json={"name": "Alternate study", "experiment_type": "optimization"},
                headers={"Idempotency-Key": str(uuid4())},
            )
            assert other.status_code == 201, other.text
            other_id = UUID(other.json()["result"]["id"])
            defined = _put_responses(
                client,
                other_id,
                {
                    "responses": [
                        {
                            "label": "Alternate mean",
                            "position": 1,
                            "is_primary": True,
                            "spec": fixture.spec.model_dump(mode="json"),
                        }
                    ]
                },
            )
            assert defined.status_code == 200, defined.text
            alternate_response = _versions(client, other_id)["Alternate mean"]
            alternate_response_id = UUID(alternate_response["id"])
            alternate_spec_version_id = UUID(alternate_response["active_spec"]["id"])
    finally:
        app.dependency_overrides.clear()
    queries = []

    def reject_observations(_conn, _cursor, statement, *_args):
        lowered = statement.lower()
        assert not any(
            f"from {table}" in lowered or f"join {table}" in lowered
            for table in (
                "measurements",
                "measurements_raw",
                "measurements_normalized",
                "assay_results",
                "scientific_manifest_chunks",
                "scientific_manifest_sources",
            )
        )
        queries.append(lowered)

    def no_evaluation(*_args, **_kwargs):
        pytest.fail("Prepared reads cannot evaluate or traverse retained input files")

    authenticate_files = publishing.assert_retained_file_unchanged
    monkeypatch.setattr(execution, "evaluate", no_evaluation)
    monkeypatch.setattr(publishing, "assert_retained_file_unchanged", no_evaluation)

    def read(summary=False):
        event.listen(fixture.engine, "before_cursor_execute", reject_observations)
        try:
            with scientific_read_session(fixture.engine) as db:
                if summary:
                    return read_study_summary(
                        db,
                        DEVELOPMENT_SANDBOX_ID,
                        experiment_id,
                        PreparedSelection(),
                        SummaryOptions(),
                    )
                return prepared_study.read_study_matrix(
                    db, DEVELOPMENT_SANDBOX_ID, experiment_id, PreparedSelection()
                )
        finally:
            event.remove(fixture.engine, "before_cursor_execute", reject_observations)

    return SimpleNamespace(
        fixture=fixture,
        experiment_id=experiment_id,
        published=published,
        alternate=alternate,
        contested=contested,
        contested_guard=contested_guard,
        alternate_response_id=alternate_response_id,
        alternate_spec_version_id=alternate_spec_version_id,
        queries=queries,
        reject_observations=reject_observations,
        no_evaluation=no_evaluation,
        authenticate_files=authenticate_files,
        read=read,
    )
