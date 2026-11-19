"""Immutable history, truthful input-evidence differences and refresh publication fences."""

import json
from datetime import datetime, timezone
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
from app.schemas.response_history import ResponseHistoryEntry
from app.services import response_history, response_jobs, retained_execution
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.retained_storage import RetainedStorageError
from app.workers import response_control
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.response_fixtures import (
    _etag,
    _put_responses,
    _versions,
    claim_response,
    release_claim,
    run_claimed,
)
from tests.planning_fixtures import _transition
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_response_foundation import _prepared_fixture


def _entry():
    _, spec, stored = _prepared_fixture()
    return ResponseHistoryEntry.model_validate_json(json.dumps({
        "job_id": str(uuid4()), "spec_version_id": str(spec.id),
        "analysis_run_id": str(stored.pointer.analysis_run_id),
        "analysis_result_id": str(stored.pointer.analysis_result_id),
        "input_manifest_id": str(stored.pointer.input_manifest_id),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "publication": {"freshness_reasons": []},
        "science": {
            "spec": spec.spec.model_dump(mode="json"), "scalar": stored.scalar,
            "output_unit": stored.evidence["output_unit"], "units": [stored.evidence["output_unit"]],
            "metric_id": stored.evidence["metric_id"], "metric_name": "Titer",
            "acquisition": None, "acquisition_reason": None, "eligible_acquisition_count": 1,
            "output_unit_reason": None, "window": stored.evidence["window"],
            "selected_count": 8, "resolver_exclusions": {"observation_withheld": 1},
            "run_origin_ts_utc": None, "run_origin_kind": None,
            "input_evidence": {"digest": "a" * 64, "observation_count": 8, "provenance_count": 1},
        },
        "dependencies": {
            "run_data_revision": "7", "catalogue_epoch": "3",
            "plan_registration_id": str(stored.pointer.plan_registration_id),
            "plan_digest": stored.pointer.plan_digest,
            "evaluator_implementation_digest": stored.pointer.implementation_digest,
            "resolver_implementation_digest": stored.manifest_resolver,
        },
        "metadata": {
            "runtime_python": "3.13.7", "runtime_implementation": "CPython", "release": None,
        },
    }))


def _compare(before, after):
    return response_history.compare_response_history(
        before, after, experiment_id=uuid4(), response_id=uuid4(), run_id=before.science.scalar.run_id,
    )


def test_history_comparison_keeps_implementation_and_runtime_changes_non_scientific():
    before = _entry()
    after = before.model_copy(update={
        "job_id": uuid4(), "analysis_run_id": uuid4(), "input_manifest_id": uuid4(),
        "science": before.science.model_copy(update={
            "scalar": before.science.scalar.model_copy(update={"implementation_digest": "0" * 64}),
        }),
        "dependencies": before.dependencies.model_copy(update={
            "evaluator_implementation_digest": "0" * 64,
            "resolver_implementation_digest": "1" * 64,
        }),
        "metadata": before.metadata.model_copy(
            update={"runtime_python": "3.13.8", "release": "sha-test"},
        ),
    })
    diff = _compare(before, after)
    assert not diff.scientific_changed and not diff.scientific_changes
    assert {change.path for change in diff.metadata_changes} == {
        "/dependencies/evaluator_implementation_digest", "/dependencies/resolver_implementation_digest",
        "/metadata/runtime_python", "/metadata/release",
    }


@pytest.mark.parametrize("change,path", [
    ({"scalar": {"value": 13.500000000000002}}, "/science/scalar/value"),
    ({"scalar": {"origin_ids": ["different-real-origin"]}}, "/science/scalar/origin_ids"),
    ({"resolver_exclusions": {"observation_withheld": 2}}, "/science/resolver_exclusions/observation_withheld"),
    ({"window": {"kind": "all", "evidence": {"native_origin": "changed"}}}, "/science/window/evidence"),
    ({"input_evidence": {"digest": "0" * 64}}, "/science/input_evidence/digest"),
    ({"output_unit": {"factor_numerator": 2}}, "/science/output_unit/factor_numerator"),
])
def test_history_reports_exact_value_unit_window_exclusion_and_origin_changes(change, path):
    before = _entry()
    data = before.model_dump(mode="json")
    for key, values in change.items():
        data["science"][key].update(values)
    after = ResponseHistoryEntry.model_validate_json(json.dumps(data))
    diff = _compare(before, after)
    assert diff.scientific_changed
    assert path in {item.path for item in diff.scientific_changes}


def test_history_preserves_negative_zero_and_absent_evidence_fields():
    assert response_history._changes(-0.0, 0.0, "/value")
    changed = response_history._changes({}, {"proof": None}, "/evidence")
    assert changed[0].before == {} and changed[0].after == {"proof": None}


@pytest.fixture
def history_fixture(scalar_fixture, guarded_database, monkeypatch, api_client):
    fixture = scalar_fixture
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    client = api_client(principal=fixture.actor)
    created = client.post("/api/experiments", headers={"Idempotency-Key": str(uuid4())},
                          json={"name": "Refresh history", "experiment_type": "optimization"})
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(fixture.engine) as db:
        db.get(Run, fixture.run_id).experiment_id = experiment_id
        register_pilot_plan(db, plan=fixture.plan, operator="test-history", activate=True)
        db.commit()
    spec = fixture.spec.model_dump(mode="json")
    spec["calculation"]["method"] = "max:v1"
    written = _put_responses(client, experiment_id, {"responses": [
        {"label": "Peak", "position": 1, "is_primary": True, "spec": spec},
    ]})
    assert written.status_code == 200, written.text
    definition = _versions(client, experiment_id)["Peak"]
    yield SimpleNamespace(
        client=client, engine=fixture.engine, actor=fixture.actor, root=fixture.root,
        database_url=guarded_database.database_url, experiment_id=experiment_id,
        run_id=fixture.run_id, response_id=definition["id"],
        version_id=definition["active_spec"]["id"],
    )


def _admit(fixture, *, manual=False, retry=False):
    operation = "recompute" if manual else "refresh"
    response = fixture.client.post(
        f"/api/experiments/{fixture.experiment_id}/responses/{operation}",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(fixture.client, fixture.experiment_id)},
        json={"run_ids": [str(fixture.run_id)], "spec_version_ids": [fixture.version_id],
              **({"retry_failed": retry} if not manual else {})},
    )
    assert response.status_code == 202, response.text
    return response


def _execute(fixture, claim=None):
    """Run the next claimed job, or ``claim``, and release it as the loop would; return its refusal."""
    claim = claim or claim_response(fixture.engine)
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
    assert _execute(fixture)[0] is None
    first_read = _history(fixture)
    assert first_read.status_code == 200, first_read.text
    before = first_read.json()["entries"][0]
    assert before["science"]["scalar"]["value"] == 3.0
    assert before["science"]["input_evidence"]["observation_count"] == 4
    assert len(before["science"]["units"]) == 1
    with Session(fixture.engine) as db:
        measurement = db.scalar(select(Measurement).where(
            Measurement.run_id == fixture.run_id, Measurement.time_hours == 0,
        ))
        measurement.value_numeric = 2.0
        normalized = db.get(MeasurementNormalized, measurement.normalized_measurement_id)
        normalized.value_numeric = 2.0
        rewrite_run_channels(db, fixture.run_id)
        db.get(Run, fixture.run_id).data_revision += 1
        db.commit()
    _admit(fixture)
    assert _execute(fixture)[0] is None
    page = _history(fixture).json()
    after = page["entries"][0]
    assert page["total"] == 2 and after["publication"] and not page["entries"][1]["publication"]
    assert page["entries"][1] == {**before, "publication": None}
    assert after["science"]["scalar"] == before["science"]["scalar"]
    compared = fixture.client.get(
        f"/api/experiments/{fixture.experiment_id}/responses/{fixture.response_id}/diff",
        params={"run_id": str(fixture.run_id), "from_execution_id": before["analysis_run_id"],
                "to_execution_id": after["analysis_run_id"]},
    )
    assert compared.status_code == 200, compared.text
    assert compared.json()["scientific_changed"]
    assert {item["path"] for item in compared.json()["scientific_changes"]} == {
        "/science/input_evidence/digest",
    }
    assert compared.headers["cache-control"] == first_read.headers["cache-control"] == "private, no-store"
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
    assert _execute(fixture)[0] is None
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
    assert _execute(fixture)[0] is None
    newer, older = _history(fixture).json()["entries"]
    assert newer["publication"] == {"freshness_reasons": []}
    assert older["publication"] is None
    compared = fixture.client.get(
        f"/api/experiments/{fixture.experiment_id}/responses/{fixture.response_id}/diff",
        params={"run_id": str(fixture.run_id), "from_execution_id": older["analysis_run_id"],
                "to_execution_id": newer["analysis_run_id"]},
    ).json()
    assert compared["before"] == older and compared["after"] == newer


@pytest.mark.integration
def test_history_names_the_release_that_computed_each_execution(history_fixture, monkeypatch):
    fixture = history_fixture
    monkeypatch.delenv("IMAGE_TAG", raising=False)
    _admit(fixture)
    assert _execute(fixture)[0] is None
    monkeypatch.setenv("IMAGE_TAG", "sha-test")
    _admit(fixture, manual=True)
    assert _execute(fixture)[0] is None
    newer, older = _history(fixture).json()["entries"]
    assert (newer["metadata"]["release"], older["metadata"]["release"]) == ("sha-test", None)
    compared = fixture.client.get(
        f"/api/experiments/{fixture.experiment_id}/responses/{fixture.response_id}/diff",
        params={"run_id": str(fixture.run_id), "from_execution_id": older["analysis_run_id"],
                "to_execution_id": newer["analysis_run_id"]},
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
    history_fixture, monkeypatch,
):
    fixture = history_fixture
    _admit(fixture)
    assert _execute(fixture)[0] is None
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
def test_resolver_only_refresh_preserves_science_and_history_is_bounded_and_readonly(
    history_fixture, monkeypatch,
):
    fixture = history_fixture
    _admit(fixture)
    assert _execute(fixture)[0] is None
    before = _history(fixture).json()["entries"][0]
    for module in (retained_execution, response_control):
        monkeypatch.setattr(module, "RESOLVER_IMPLEMENTATION_DIGEST", "1" * 64)
    matrix = fixture.client.get(f"/api/experiments/{fixture.experiment_id}/matrix").json()
    assert matrix["rows"][0]["cells"][0]["freshness_reasons"] == ["resolver_changed"]
    _admit(fixture)
    assert _execute(fixture)[0] is None
    after = _history(fixture).json()["entries"][0]
    assert after["publication"] and before["science"] == after["science"]

    def no_input_scans(_connection, _cursor, statement, *_args):
        sql = statement.lower()
        assert not any(f"from {table}" in sql or f"join {table}" in sql
                       for table in ("measurements", "measurements_normalized", "measurements_raw"))

    from app.db import database
    event.listen(database.engine, "before_cursor_execute", no_input_scans)
    try:
        assert _history(fixture).status_code == 200
        hidden = fixture.client.get(
            f"/api/experiments/{fixture.experiment_id}/responses/{fixture.response_id}/diff",
            params={"run_id": str(fixture.run_id), "from_execution_id": before["analysis_run_id"],
                    "to_execution_id": str(uuid4())},
        )
        assert hidden.status_code == 404 and hidden.json()["detail"]["code"] == "not_found"
        monkeypatch.setattr(response_history, "HISTORY_BYTES", 1)
        refused = _history(fixture)
        assert refused.status_code == 413 and refused.json()["detail"]["code"] == "response_history_too_large"
    finally:
        event.remove(database.engine, "before_cursor_execute", no_input_scans)
    with Session(fixture.engine) as db:
        assert db.query(ResponseJob).count() == db.query(AnalysisRun).count() == 2
        assert db.query(ExperimentResponseResult).count() == 1


@pytest.mark.integration
def test_newer_success_wins_out_of_order_and_completion_keeps_frozen_pins(history_fixture, monkeypatch):
    fixture = history_fixture
    assert _transition(fixture.client, fixture.experiment_id, {"action": "start"}).status_code == 200
    _admit(fixture)
    older = claim_response(fixture.engine)
    assert older is not None
    with monkeypatch.context() as unseen:
        # Durable rows admitted before recompute skipped live pairs can still race.
        unseen.setattr(response_jobs, "matching_response_jobs", lambda *_: {})
        _admit(fixture, manual=True)
    newer_refused, newer = _execute(fixture)
    assert newer_refused is None
    assert _execute(fixture, older)[0] is None
    entries = _history(fixture).json()["entries"]
    assert len(entries) == 2 and entries[0]["job_id"] == str(newer.job_id)
    assert entries[0]["publication"] and not entries[1]["publication"]
    with Session(fixture.engine) as db:
        db.execute(text("CREATE TEMP TABLE jobs (id uuid, enqueue_order bigint)"))
        with pytest.raises(IntegrityError, match="older admission"):
            db.execute(text("""UPDATE public.experiment_response_results SET
                job_id=:job, analysis_run_id=:execution, analysis_result_id=:result,
                input_manifest_id=:manifest WHERE run_id=:run"""), {
                    "job": older.job_id, "execution": entries[1]["analysis_run_id"],
                    "result": entries[1]["analysis_result_id"], "manifest": entries[1]["input_manifest_id"],
                    "run": fixture.run_id,
                })
        db.rollback()
    _admit(fixture, manual=True)
    completed = _transition(fixture.client, fixture.experiment_id, {
        "action": "complete", "conclusion": "Freeze the reviewed peak.",
    })
    assert completed.status_code == 200, completed.text
    root = f"/api/experiments/{fixture.experiment_id}/completion-snapshots"
    snapshot_id = fixture.client.get(root).json()["snapshots"][0]["id"]
    frozen = fixture.client.get(f"{root}/{snapshot_id}").json()
    assert frozen["scalar_pins"]["total"] == 1
    assert _execute(fixture)[0] is None
    assert fixture.client.get(f"{root}/{snapshot_id}").json() == frozen
    matrix = fixture.client.get(f"/api/experiments/{fixture.experiment_id}/matrix").json()
    assert matrix["rows"][0]["cells"][0]["refresh"] is None
    current = [entry for entry in _history(fixture).json()["entries"] if entry["publication"]]
    assert current == [entries[0]]
    refused = fixture.client.post(
        f"/api/experiments/{fixture.experiment_id}/responses/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(fixture.client, fixture.experiment_id)},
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
