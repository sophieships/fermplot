"""Immutable history, truthful input-evidence differences and refresh publication fences."""

import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisRun,
    ExperimentResponseResult,
    Measurement,
    MeasurementNormalized,
    ResponseJob,
    RetainedStorageCapacity,
    Run,
    ScientificStorageBudget,
)
from app.services import response_history, response_jobs, retained_execution
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.retained_storage import RetainedStorageError
from app.workers import response_control
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.planning_fixtures import _transition
from tests.response_fixtures import (
    _etag,
    _put_responses,
    _versions,
    claim_response,
    publish_claimed_response,
    publish_next_response,
    release_claim,
    run_claimed,
)
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture


@pytest.fixture
def history_fixture(scalar_fixture, guarded_database, monkeypatch, api_client):
    fixture = scalar_fixture
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    client = api_client(principal=fixture.actor)
    created = client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Refresh history", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(fixture.engine) as db:
        db.get(Run, fixture.run_id).experiment_id = experiment_id
        register_pilot_plan(db, plan=fixture.plan, operator="test-history", activate=True)
        db.commit()
    spec = fixture.spec.model_dump(mode="json")
    spec["calculation"]["method"] = "max:v1"
    written = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"label": "Peak", "position": 1, "is_primary": True, "spec": spec},
            ]
        },
    )
    assert written.status_code == 200, written.text
    definition = _versions(client, experiment_id)["Peak"]
    yield SimpleNamespace(
        client=client,
        engine=fixture.engine,
        actor=fixture.actor,
        root=fixture.root,
        database_url=guarded_database.database_url,
        experiment_id=experiment_id,
        run_id=fixture.run_id,
        response_id=definition["id"],
        version_id=definition["active_spec"]["id"],
    )


def _admit(fixture, *, manual=False, retry=False):
    operation = "recompute" if manual else "refresh"
    response = fixture.client.post(
        f"/api/experiments/{fixture.experiment_id}/responses/{operation}",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": _etag(fixture.client, fixture.experiment_id),
        },
        json={
            "run_ids": [str(fixture.run_id)],
            "spec_version_ids": [fixture.version_id],
            **({"retry_failed": retry} if not manual else {}),
        },
    )
    assert response.status_code == 202, response.text
    return response


def _execute(fixture):
    """Run one attempt of the next response job and release it if refused."""
    claim = claim_response(fixture.engine)
    assert claim is not None
    refused = run_claimed(claim, database_url=fixture.database_url, storage_root=fixture.root)
    if refused is not None:
        release_claim(fixture.engine, claim, refused.code)
    return refused, claim


def _history(fixture, **params):
    return fixture.client.get(
        f"/api/experiments/{fixture.experiment_id}/responses/{fixture.response_id}/history",
        params={"run_id": str(fixture.run_id), **params},
    )


@pytest.mark.integration
def test_history_retains_old_results_and_detects_changed_inputs_with_equal_scalars(history_fixture):
    fixture = history_fixture
    _admit(fixture)
    publish_next_response(fixture)
    first_read = _history(fixture)
    assert first_read.status_code == 200, first_read.text
    before = first_read.json()["entries"][0]
    metric_id = before["science"]["metric_id"]
    assert (
        f'"key":"response_input","value":{{"metric_id":"{metric_id}",'
        '"source_kind":"measurements","assay_method":null}'
    ) in first_read.text
    assert before["science"]["scalar"]["value"] == 3.0
    assert before["science"]["input_evidence"]["observation_count"] == 4
    assert len(before["science"]["units"]) == 1
    with Session(fixture.engine) as db:
        measurement = db.scalar(
            select(Measurement).where(
                Measurement.run_id == fixture.run_id,
                Measurement.time_hours == 0,
            )
        )
        measurement.value_numeric = 2.0
        normalized = db.get(MeasurementNormalized, measurement.normalized_measurement_id)
        normalized.value_numeric = 2.0
        rewrite_run_channels(db, fixture.run_id)
        db.get(Run, fixture.run_id).data_revision += 1
        db.commit()
    _admit(fixture)
    publish_next_response(fixture)
    page = _history(fixture).json()
    after = page["entries"][0]
    assert page["total"] == 2 and after["publication"] and not page["entries"][1]["publication"]
    assert page["entries"][1] == {**before, "publication": None}
    assert after["science"]["scalar"] == before["science"]["scalar"]
    compared = fixture.client.get(
        f"/api/experiments/{fixture.experiment_id}/responses/{fixture.response_id}/diff",
        params={
            "run_id": str(fixture.run_id),
            "from_execution_id": before["analysis_run_id"],
            "to_execution_id": after["analysis_run_id"],
        },
    )
    assert compared.status_code == 200, compared.text
    assert compared.json()["scientific_changed"]
    assert {item["path"] for item in compared.json()["scientific_changes"]} == {
        "/science/input_evidence/digest",
    }
    assert (
        compared.headers["cache-control"]
        == first_read.headers["cache-control"]
        == "private, no-store"
    )
    assert _history(fixture, limit=1, offset=1).json()["entries"] == [page["entries"][1]]
    frozen_pointer = after["analysis_run_id"]
    _admit(fixture, manual=True)
    with Session(fixture.engine) as db:
        db.get(Run, fixture.run_id).data_revision += 1
        db.commit()
    failed, _ = _execute(fixture)
    assert failed.code == "dependencies_changed"
    assert _history(fixture).json()["entries"][0]["analysis_run_id"] == frozen_pointer


@pytest.mark.integration
def test_the_published_entry_is_stale_for_the_reasons_the_matrix_gives(history_fixture):
    fixture = history_fixture
    _admit(fixture)
    publish_next_response(fixture)
    [published] = _history(fixture).json()["entries"]
    assert published["publication"] == {"freshness_reasons": []}
    with Session(fixture.engine) as db:
        db.get(Run, fixture.run_id).data_revision += 1
        db.commit()
    matrix = fixture.client.get(f"/api/experiments/{fixture.experiment_id}/matrix").json()
    assert matrix["rows"][0]["cells"][0]["freshness_reasons"] == ["run_changed"]
    [stale] = _history(fixture).json()["entries"]
    assert stale["publication"] == {"freshness_reasons": ["run_changed"]}
    _admit(fixture)
    publish_next_response(fixture)
    newer, older = _history(fixture).json()["entries"]
    assert newer["publication"] == {"freshness_reasons": []}
    assert older["publication"] is None
    compared = fixture.client.get(
        f"/api/experiments/{fixture.experiment_id}/responses/{fixture.response_id}/diff",
        params={
            "run_id": str(fixture.run_id),
            "from_execution_id": older["analysis_run_id"],
            "to_execution_id": newer["analysis_run_id"],
        },
    ).json()
    assert compared["before"] == older and compared["after"] == newer


@pytest.mark.integration
def test_history_names_the_release_that_computed_each_execution(history_fixture, monkeypatch):
    fixture = history_fixture
    monkeypatch.delenv("IMAGE_TAG", raising=False)
    _admit(fixture)
    publish_next_response(fixture)
    monkeypatch.setenv("IMAGE_TAG", "sha-test")
    _admit(fixture, manual=True)
    publish_next_response(fixture)
    newer, older = _history(fixture).json()["entries"]
    assert (newer["metadata"]["release"], older["metadata"]["release"]) == ("sha-test", None)
    compared = fixture.client.get(
        f"/api/experiments/{fixture.experiment_id}/responses/{fixture.response_id}/diff",
        params={
            "run_id": str(fixture.run_id),
            "from_execution_id": older["analysis_run_id"],
            "to_execution_id": newer["analysis_run_id"],
        },
    ).json()
    assert not compared["scientific_changed"]
    assert [item["path"] for item in compared["metadata_changes"]] == ["/metadata/release"]
    monkeypatch.setenv("IMAGE_TAG", "sha-later")
    matrix = fixture.client.get(f"/api/experiments/{fixture.experiment_id}/matrix").json()
    assert matrix["rows"][0]["cells"][0]["freshness_reasons"] == []
    with Session(fixture.engine) as db:
        assert db.get(AnalysisRun, UUID(newer["analysis_run_id"])).release == "sha-test"


@pytest.mark.integration
def test_a_manifest_retained_under_the_earlier_plan_identity_still_reads(
    history_fixture,
    monkeypatch,
):
    fixture = history_fixture
    _admit(fixture)
    publish_next_response(fixture)
    current = _history(fixture).json()
    bounded = response_history._bounded_rows

    def earlier_identity(db, statement):
        rows = []
        for row in bounded(db, statement):
            context = json.loads(json.dumps(row.context))
            approval = context["plan"]["consumed_approval"]
            approval["dimensionless"] = approval.pop("absent_unit") is None
            context["plan"]["schema_version"] = 1
            rows.append(SimpleNamespace(**{**row._asdict(), "context": context}))
        return rows

    monkeypatch.setattr(response_history, "_bounded_rows", earlier_identity)
    earlier = _history(fixture)
    assert earlier.status_code == 200, earlier.text
    assert earlier.json() == current


@pytest.mark.integration
def test_history_refuses_a_manifest_with_a_nontext_metric_name(history_fixture, monkeypatch):
    fixture = history_fixture
    _admit(fixture)
    publish_next_response(fixture)
    bounded = response_history._bounded_rows

    def malformed_metric(db, statement):
        rows = []
        for row in bounded(db, statement):
            context = json.loads(json.dumps(row.context))
            context["metric"]["name"] = None
            rows.append(SimpleNamespace(**{**row._asdict(), "context": context}))
        return rows

    monkeypatch.setattr(response_history, "_bounded_rows", malformed_metric)
    response = _history(fixture)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "response_history_unavailable"


@pytest.mark.integration
def test_resolver_only_refresh_preserves_science_and_history_is_bounded_and_readonly(
    history_fixture,
    monkeypatch,
):
    fixture = history_fixture
    _admit(fixture)
    publish_next_response(fixture)
    before = _history(fixture).json()["entries"][0]
    for module in (retained_execution, response_control):
        monkeypatch.setattr(module, "RESOLVER_IMPLEMENTATION_DIGEST", "1" * 64)
    matrix = fixture.client.get(f"/api/experiments/{fixture.experiment_id}/matrix").json()
    assert matrix["rows"][0]["cells"][0]["freshness_reasons"] == ["resolver_changed"]
    _admit(fixture)
    publish_next_response(fixture)
    after = _history(fixture).json()["entries"][0]
    assert after["publication"] and before["science"] == after["science"]

    def no_input_scans(_connection, _cursor, statement, *_args):
        sql = statement.lower()
        assert not any(
            f"from {table}" in sql or f"join {table}" in sql
            for table in ("measurements", "measurements_normalized", "measurements_raw")
        )

    from app.db import database

    event.listen(database.engine, "before_cursor_execute", no_input_scans)
    try:
        assert _history(fixture).status_code == 200
        hidden = fixture.client.get(
            f"/api/experiments/{fixture.experiment_id}/responses/{fixture.response_id}/diff",
            params={
                "run_id": str(fixture.run_id),
                "from_execution_id": before["analysis_run_id"],
                "to_execution_id": str(uuid4()),
            },
        )
        assert hidden.status_code == 404 and hidden.json()["detail"]["code"] == "not_found"
        monkeypatch.setattr(response_history, "HISTORY_BYTES", 1)
        refused = _history(fixture)
        assert (
            refused.status_code == 413
            and refused.json()["detail"]["code"] == "response_history_too_large"
        )
    finally:
        event.remove(database.engine, "before_cursor_execute", no_input_scans)
    with Session(fixture.engine) as db:
        assert db.query(ResponseJob).count() == db.query(AnalysisRun).count() == 2
        assert db.query(ExperimentResponseResult).count() == 1


@pytest.mark.integration
def test_newer_success_wins_out_of_order_and_completion_keeps_frozen_pins(
    history_fixture, monkeypatch
):
    fixture = history_fixture
    assert (
        _transition(fixture.client, fixture.experiment_id, {"action": "start"}).status_code == 200
    )
    _admit(fixture)
    older = claim_response(fixture.engine)
    assert older is not None
    with monkeypatch.context() as unseen:
        # Durable rows admitted before recompute skipped live pairs can still race.
        unseen.setattr(response_jobs, "matching_response_jobs", lambda *_, **__: {})
        _admit(fixture, manual=True)
    newer = publish_next_response(fixture)
    publish_claimed_response(
        fixture.engine, older, database_url=fixture.database_url, storage_root=fixture.root
    )
    entries = _history(fixture).json()["entries"]
    assert len(entries) == 2 and entries[0]["job_id"] == str(newer.job_id)
    assert entries[0]["publication"] and not entries[1]["publication"]
    with Session(fixture.engine) as db:
        db.execute(text("CREATE TEMP TABLE jobs (id uuid, enqueue_order bigint)"))
        with pytest.raises(IntegrityError, match="older admission"):
            db.execute(
                text("""UPDATE public.experiment_response_results SET
                job_id=:job, analysis_run_id=:execution, analysis_result_id=:result,
                input_manifest_id=:manifest WHERE run_id=:run"""),
                {
                    "job": older.job_id,
                    "execution": entries[1]["analysis_run_id"],
                    "result": entries[1]["analysis_result_id"],
                    "manifest": entries[1]["input_manifest_id"],
                    "run": fixture.run_id,
                },
            )
        db.rollback()
    _admit(fixture, manual=True)
    completed = _transition(
        fixture.client,
        fixture.experiment_id,
        {
            "action": "complete",
            "conclusion": "Freeze the reviewed peak.",
        },
    )
    assert completed.status_code == 200, completed.text
    root = f"/api/experiments/{fixture.experiment_id}/completion-snapshots"
    snapshot_id = fixture.client.get(root).json()["snapshots"][0]["id"]
    frozen = fixture.client.get(f"{root}/{snapshot_id}").json()
    assert frozen["scalar_pins"]["total"] == 1
    publish_next_response(fixture)
    assert fixture.client.get(f"{root}/{snapshot_id}").json() == frozen
    matrix = fixture.client.get(f"/api/experiments/{fixture.experiment_id}/matrix").json()
    assert matrix["rows"][0]["cells"][0]["refresh"] is None
    current = [entry for entry in _history(fixture).json()["entries"] if entry["publication"]]
    assert current == [entries[0]]
    refused = fixture.client.post(
        f"/api/experiments/{fixture.experiment_id}/responses/refresh",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": _etag(fixture.client, fixture.experiment_id),
        },
        json={"run_ids": [str(fixture.run_id)], "spec_version_ids": [fixture.version_id]},
    )
    assert refused.status_code == 409
    with Session(fixture.engine) as db:
        assert db.query(ResponseJob).count() == 3


@pytest.mark.integration
def test_attempt_that_fails_before_any_chunk_releases_its_reserve(history_fixture, monkeypatch):
    fixture = history_fixture

    def reserved():
        with Session(fixture.engine) as db:
            return (
                db.get(RetainedStorageCapacity, 1).reserved_bytes,
                db.scalar(select(ScientificStorageBudget.reserved_bytes)),
            )

    def refuse(*args, **kwargs):
        raise RetainedStorageError("retained_snapshot_timeout")

    before = reserved()
    monkeypatch.setattr(response_control, "prepare_retained_scalar", refuse)
    _admit(fixture)
    refused, _ = _execute(fixture)
    assert refused.code == "storage_refused"
    assert reserved() == before
