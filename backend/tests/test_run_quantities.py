from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import AnalysisRun, ResponseJob, ScientificInputManifest
from app.workers.response_control import QUANTITY_KIND
from tests.response_fixtures import _spec, claim_response, publish_next_response, run_claimed
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = pytest.mark.integration


def _declare(study):
    path = f"/api/runs/{study.run_id}/quantities"
    spec = _spec(study.catalogue, "sample_mean:v1")
    preview = study.client.post(path + "/preview", json=spec)
    assert preview.status_code == 200, preview.text
    body = {"action": "declare", "name": "Mean", "spec": spec, "review": preview.json()["review"]}
    response = study.client.post(path, json=body, headers={"Idempotency-Key": str(uuid4())})
    assert response.status_code == 200, response.text
    return path


def test_same_retained_result_on_run_and_experiment(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    response = publish_next_response(study)
    path = _declare(study)
    claim = claim_response(study.engine, QUANTITY_KIND)
    assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
    (result,) = study.client.get(path).json()
    cell = study.client.get(f"/api/experiments/{study.experiment_id}/matrix").json()["rows"][0][
        "cells"
    ][0]
    assert result["published"]["value"]["result"]["value"] == cell["scalar"]["value"] == 2
    assert result["published"]["stale_reasons"] == []
    with Session(study.engine) as db:
        job = db.get_one(ResponseJob, response.job_id)
        analysis = db.get_one(AnalysisRun, job.analysis_run_id)
        experiment = db.get_one(ScientificInputManifest, analysis.input_manifest_id)
        run = db.get_one(ScientificInputManifest, UUID(result["published"]["manifest_id"]))
        expected = {c["key"]: c for c in experiment.context["choices"]}
        evidence = {c["key"]: c for c in run.context["choices"]}
        assert evidence["result_method_and_version"] == expected["result_method_and_version"]
        assert evidence["raw_reading_immutable"] == expected["raw_reading_immutable"]
        assert {k: v["value"] for k, v in evidence.items()} == {
            k: v["value"] for k, v in expected.items()
        }


def test_removed_declaration_fences_a_claim(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    path = _declare(study)
    claim = claim_response(study.engine, QUANTITY_KIND)
    response = study.client.post(
        path,
        json={"action": "remove", "current_job_id": str(claim.job_id), "change_reason": "cleanup"},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    refusal = run_claimed(claim, database_url=study.database_url, storage_root=study.root)
    assert refusal is not None and refusal.code == "spec_version_stale"
    assert study.client.get(path).json() == []
