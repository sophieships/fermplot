"""Prospective checks use the reviewed prediction and one fresh bound run."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.endpoints import experiment_effects
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.domain import MeasurementType, Run, Unit
from app.workers.ingestion import IngestionWorker
from tests.analysis_plan_fixtures import refresh_effects_reference, refresh_effects_values
from tests.analysis_plan_fixtures import study as study
from tests.delegated_fixtures import VIEWER_USER_ID
from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.planning_fixtures import _destination_upload
from tests.response_fixtures import _etag, _versions
from tests.retained_execution_fixtures import attach_retained_source
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_read_fixtures import curated_measurement, stage_fixture_readings
from tests.test_effects_artifact_api import _invalidate

pytestmark = pytest.mark.integration
PATH = "/effects/confirmations"


def _seed_noisy(study, values=(2.9, 3.1, 3.1, 2.9)):
    refresh_effects_values(study, values)


def _review(study, *, block=None, **values):
    effects = study.client.get(study.root + "/effects").json()
    query = {
        "response_id": effects["responses"][0]["response_id"],
        "setting": [f"{key}:{values[name]}" for name, key in effects["factor_ids"].items()],
    }
    if block:
        query["block"] = block
    read = study.client.get(study.root + "/effects/prediction", params=query)
    assert read.status_code == 200, read.text
    review = read.json()["confirmation"]
    headers = {"If-Match": read.headers["ETag"], "Idempotency-Key": str(uuid4())}
    body = {
        **query,
        "review_digest": review["review_digest"] if review else "0" * 64,
        "position": 25,
    }
    return read.json(), body, headers


def _history(study, **query):
    read = study.client.get(study.root + PATH, params=query)
    assert read.status_code == 200, read.text
    assert read.headers["Cache-Control"] == "private, no-store"
    return read.json()["confirmations"]


def _commit(study, body, headers):
    result = study.client.post(study.root + PATH, json=body, headers=headers)
    assert result.status_code == 200, result.text
    item = _history(study)[0]
    assert item["record_revision"] == result.json()["result"]["record_revision"]
    return item


def _draft(study):
    with Session(study.engine) as db, db.begin():
        run = Run(
            id=uuid4(),
            name="Validation",
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            origin_kind="declared",
            origin_ts_utc=datetime(2026, 1, 1, tzinfo=UTC),
        )
        db.add(run)
        return run.id


def _bind(study, unit_id, run_id, status=200):
    study.write(
        "POST", "/runs", {"bindings": [{"run_id": str(run_id), "unit_id": unit_id}]}, status=status
    )


def _publish(study, root, run_id, value):
    with Session(study.engine) as db, db.begin():
        metric = db.scalars(select(MeasurementType).where(MeasurementType.code == "glucose")).one()
        run = db.get_one(Run, run_id)
        stage_fixture_readings(
            db, curated_measurement(run, metric, time_hours=1, value=value, quality="good")
        )
        attach_retained_source(db, run, root, quota=False)
        run.data_revision += 1
    study.refresh([run_id])


@pytest.mark.parametrize("study", ["factorial"], indirect=True)
def test_a_saved_interval_keeps_its_group_average_target_for_one_bound_run(study, scalar_fixture):
    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {"schema_version": 1, "effects_model": "main_effects"}},
    )
    refresh_effects_values(study, [1, 3, 5, 7.2, 7, 9, 11, 13.2])
    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write(
        "PUT",
        "/design-units",
        {
            "units": [
                {
                    "id": unit["id"],
                    "replicate_kind": "grouped",
                    "replicate_group": f"Preparation {i % 4}",
                }
                for i, unit in enumerate(sorted(units, key=lambda unit: unit["position"]))
            ]
        },
    )
    original, body, headers = _review(study, Dose="2", Feed="2")
    assert original["prediction"]["runs_per_unit"] == [2, 2]
    assert original["prediction"]["prediction"][1] < 7
    item = _commit(study, body, headers)
    run_id = _draft(study)
    _bind(study, item["unit_id"], run_id)
    _publish(study, scalar_fixture.root, run_id, 7)
    [check] = _history(study)
    assert check["original"] == original
    assert check["observed"] == 7
    assert check["inside"] is False


@pytest.mark.reference
@pytest.mark.parametrize("study", ["factorial"], indirect=True)
def test_model_changes_before_the_result_and_only_the_original_interval_governs(
    study, scalar_fixture
):
    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {"schema_version": 1, "effects_model": "two_factor_interactions"}},
    )
    refresh_effects_values(study, [10.1, 2.1, 1.9, 9.9, 9.9, 1.9, 2.1, 10.1])
    original, body, headers = _review(study, Dose="2", Feed="2")
    item = _commit(study, body, headers)
    assert item["status"] == "awaiting_result"
    assert item["run_id"] is item["observed"] is item["inside"] is None
    assert item["original"] == original
    assert original["prediction"]["estimate"] == pytest.approx(10)
    low, high = original["prediction"]["prediction"]
    assert 6 < low < 10 < high
    assert original["confirmation"]["confidence_level"] == 0.95
    run_id = _draft(study)
    _bind(study, item["unit_id"], run_id)
    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {"schema_version": 1, "effects_model": "main_effects"}},
    )
    current, next_body, next_headers = _review(study, Dose="2", Feed="2")
    assert current["prediction"]["estimate"] == pytest.approx(6)
    assert (
        current["confirmation"]["analysis_plan_revision"]
        > original["confirmation"]["analysis_plan_revision"]
    )
    assert current["inputs_digest"] != original["inputs_digest"]
    assert _history(study)[0]["status"] == "awaiting_result"
    later = _commit(study, {**next_body, "position": 26}, next_headers)
    _publish(study, scalar_fixture.root, run_id, 6)
    [waiting, check] = _history(study)
    assert waiting == later
    assert waiting["original"] == current
    assert waiting["status"] == "awaiting_result"
    assert _history(study, offset=1, limit=1) == [check]
    assert check["original"] == original
    assert check["status"] == "compared"
    assert check["observed"] == 6
    assert check["inside"] is False
    assert check["meets_original_limit"] is None
    [live] = study.effects()["fit"]["confirmations"]
    assert live["inside"] is True
    _invalidate(study, study.run_ids[0])
    assert study.effects()["withheld"] == "responses_not_current"
    assert _history(study) == [later, check]
    _invalidate(study, run_id)
    [stale] = _history(study, offset=1)
    assert stale["reason"] == "result_not_current"
    assert stale["inside"] is stale["observed"] is None


@pytest.mark.core
@pytest.mark.parametrize("study", ["mixed"], indirect=True)
def test_exact_setting_reserved_once_and_sealed_to_the_plan_and_response(study, migrated_engine):
    _seed_noisy(study)
    study.write(
        "PUT",
        "/design-units",
        {"units": [{"position": 12, "sample_role": "treatment", "design_role": "validation"}]},
    )
    assert _history(study) == []
    original, body, headers = _review(study, Dose="6.000000000000000001", Feed="low:light")
    item = _commit(study, body, headers)
    path = study.root + PATH
    replay = study.client.post(path, json=body, headers=headers)
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["result"]["record_revision"] == item["record_revision"]
    changed = study.client.post(path, json={**body, "position": 27}, headers=headers)
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "idempotency_key_mismatch"
    assert _history(study) == [item]
    units = study.client.get(study.root + "/design-units").json()["units"]
    unit = next(row for row in units if row["id"] == item["unit_id"])
    assert unit["current_run_id"] is None
    assert (unit["design_role"], unit["replicate_kind"]) == ("validation", "independent")
    cells = study.client.get(study.root + "/conditions").json()["assignments"]
    planned = {r["factor_id"]: r for r in cells if r["unit_id"] == item["unit_id"]}
    dose, feed = original["confirmation"]["factor_values"]
    assert planned[dose["factor_id"]]["value_numeric"] == "6.000000000000000001"
    assert planned[feed["factor_id"]]["value_categorical"] == "low:light"
    assert planned[dose["factor_id"]]["factor_version"]["id"] == dose["factor_version_id"]
    assert dose["dimensionless"] and not feed["dimensionless"]
    for statement in (
        "UPDATE experiment_confirmations SET payload = '{}' WHERE unit_id = :unit",
        "DELETE FROM experiment_confirmations WHERE unit_id = :unit",
    ):
        assert _refused(migrated_engine, statement, {"unit": item["unit_id"]})[0] == "23514"
    rejected = _refused(
        migrated_engine,
        """
        INSERT INTO experiment_confirmations
        SELECT :unit, :workspace, experiment_id, plan_revision_id, change_id,
               response_id, spec_version_id, payload FROM experiment_confirmations
    """,
        {"unit": units[0]["id"], "workspace": COMPANY_HISTORY_ID},
    )
    assert rejected[0] == "23503"
    assert _history(study)[0]["original"] == original


@pytest.mark.reference
@pytest.mark.parametrize("study", ["blocked-composite"], indirect=True)
def test_block_average_and_substitutions_cannot_be_committed(study):
    refresh_effects_reference(study, "E2")
    path = study.root + PATH
    center = {"A": "1.95", "B": "0.35"}
    average, request, headers = _review(study, **center)
    assert average["confirmation"] is None
    assert average["confirmation_reason"] == "execution_block_required"
    refused = study.client.post(path, json=request, headers=headers)
    assert refused.json()["detail"]["code"] == "confirmation_unavailable"
    assert refused.json()["detail"]["reason"] == "execution_block_required"
    reviewed, body, headers = _review(study, **center, block="late")
    changed = [body["setting"][0].split(":")[0] + ":1.950000000000000001", body["setting"][1]]
    for edit in ({"setting": changed}, {"block": "early"}):
        refused = study.client.post(path, json={**body, **edit}, headers=headers)
        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "inputs_changed"
    assert _history(study) == []
    saved = _commit(study, body, headers)
    assert saved["original"]["prediction"]["prediction"] == pytest.approx(
        [5.326760, 5.650145], abs=1e-6
    )
    assert saved["original"]["prediction"]["estimate"] == pytest.approx(5.488452, abs=1e-6)
    assert saved["original"]["prediction"]["block"] == "late"
    for edit in (
        {"block_label": "early"},
        {"design_role": "factorial"},
        {"replicate_kind": "grouped"},
    ):
        study.write(
            "PUT", "/design-units", {"units": [{"id": saved["unit_id"], **edit}]}, status=409
        )
    factor = reviewed["confirmation"]["factor_values"][0]
    for edit in ({"value_numeric": "1.94"}, {"clear": True}):
        study.write(
            "PUT",
            "/conditions",
            {
                "assignments": [
                    {
                        "unit_id": saved["unit_id"],
                        "factor_id": factor["factor_id"],
                        "kind": "planned",
                        **edit,
                    }
                ]
            },
            status=409,
        )


@pytest.mark.core
def test_stale_inputs_before_and_during_commit_leave_no_unit(study, monkeypatch):
    _seed_noisy(study)
    _, body, headers = _review(study, Dose="6")
    before = study.client.get(study.root + "/design-units").json()
    prepare = experiment_effects.prepare_confirmation

    def change_after_fit(*args, **kwargs):
        result = prepare(*args, **kwargs)
        _invalidate(study, study.run_ids[0])
        return result

    monkeypatch.setattr(experiment_effects, "prepare_confirmation", change_after_fit)
    refused = study.client.post(study.root + PATH, json=body, headers=headers)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "inputs_changed"
    monkeypatch.setattr(experiment_effects, "prepare_confirmation", prepare)
    study.refresh(study.run_ids[:1])
    refused = study.client.post(study.root + PATH, json=body, headers=headers)
    assert refused.json()["detail"]["code"] == "inputs_changed"
    assert study.client.get(study.root + "/design-units").json() == before
    assert _history(study) == []
    assert _etag(study.client, study.experiment_id) == headers["If-Match"]


@pytest.mark.core
def test_commit_requires_scientist_visibility_key_and_review_etag(
    study, api_client, principal_factory
):
    _seed_noisy(study)
    _, body, headers = _review(study, Dose="6")
    path = study.root + PATH
    assert (
        study.client.post(path, json=body, headers={"If-Match": headers["If-Match"]}).status_code
        == 422
    )
    assert (
        study.client.post(path, json=body, headers={"Idempotency-Key": str(uuid4())}).status_code
        == 428
    )
    assert (
        study.client.post(path, json={**body, "prediction": 12}, headers=headers).status_code == 422
    )
    item = _commit(study, body, headers)
    stale = study.client.post(path, json=body, headers={**headers, "Idempotency-Key": str(uuid4())})
    assert stale.status_code == 412
    for unknown in ({"response_id": str(uuid4())}, {"setting": [f"{uuid4()}:6"]}):
        hidden = study.client.post(path, json={**body, **unknown}, headers=headers)
        assert hidden.status_code == 404
        assert hidden.json() == {"detail": {"code": "not_found"}}
    viewer = api_client(
        principal=principal_factory(
            "viewer",
            id=VIEWER_USER_ID,
            principal_type="user",
            roles=[],
            workspace_id=DEVELOPMENT_SANDBOX_ID,
        )
    )
    assert viewer.get(path).json()["confirmations"] == [item]
    assert viewer.post(path, json=body, headers=headers).status_code == 403
    outsider = api_client(
        principal=principal_factory(
            "scientist",
            id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            roles=["scientist"],
            workspace_id=COMPANY_HISTORY_ID,
        )
    )
    for hidden in (
        outsider.get(path),
        outsider.post(path, json=body, headers=headers),
    ):
        assert hidden.status_code == 404
        assert hidden.json() == {"detail": {"code": "not_found"}}


def test_binding_and_move_reject_prior_runs_and_replacement_after_unassignment(
    study, scalar_fixture
):
    old = _draft(study)
    _seed_noisy(study)
    _, body, headers = _review(study, Dose="6")
    item = _commit(study, body, headers)
    unit_id = item["unit_id"]
    _bind(study, unit_id, old, 409)
    experiment = str(study.experiment_id)
    refused = study.client.post(
        "/api/experiments/move-runs",
        headers={"Idempotency-Key": str(uuid4())},
        json={
            "moves": [
                {
                    "expected_home_experiment_id": experiment,
                    "experiment_id": experiment,
                    "run_id": str(study.run_ids[0]),
                    "unit_id": unit_id,
                }
            ],
            "expected_revisions": {experiment: item["record_revision"]},
            "reason": "Assign existing run",
        },
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "confirmation_requires_fresh_run"
    run = _draft(study)
    _bind(study, unit_id, run)
    _publish(study, scalar_fixture.root, run, 3)
    assert _history(study)[0]["inside"] is True
    study.write("POST", f"/runs/{run}/unassign", {"reason": "Withdraw check"})
    _bind(study, unit_id, _draft(study), 409)
    [closed] = _history(study)
    assert closed["reason"] == "binding_closed"
    assert closed["inside"] is None


def test_recorded_deviation_or_replaced_response_never_judges_the_saved_prediction(
    study, scalar_fixture
):
    _seed_noisy(study)
    original, body, headers = _review(study, Dose="6")
    item = _commit(study, body, headers)
    run = _draft(study)
    _bind(study, item["unit_id"], run)
    _publish(study, scalar_fixture.root, run, 0)
    [compared] = _history(study)
    assert compared["observed"] == 0
    factor_id = original["confirmation"]["factor_values"][0]["factor_id"]
    study.write("PUT", "/factors", {"factors": [{"id": factor_id, "name": "Amount"}]})
    recorded = {
        "unit_id": item["unit_id"],
        "factor_id": factor_id,
        "kind": "recorded",
        "value_numeric": "6",
        "provenance": "Instrument",
    }
    study.write("PUT", "/conditions", {"assignments": [recorded]})
    assert _history(study) == [compared]
    corrected = {**recorded, "value_numeric": "6.000000000000000001", "reason": "Full precision"}
    study.write("PUT", "/conditions", {"assignments": [corrected]})
    [changed] = _history(study)
    assert changed["reason"] == "setting_changed" and changed["inside"] is None
    spec = _versions(study.client, study.experiment_id)["Peak"]["active_spec"]["spec"]
    spec["calculation"]["method"] = "min:v1"
    study.write("PUT", "/responses", {"responses": [{"id": body["response_id"], "spec": spec}]})
    study.refresh([run])
    [changed] = _history(study)
    assert changed["reason"] == "response_changed"
    assert changed["observed"] is changed["inside"] is None
    assert changed["original"] == original


def test_prediction_must_be_exactly_storable_in_the_active_factor_units(study):
    _seed_noisy(study)
    path = study.root + PATH
    for dose in ("6.0000000000000000001", "6"):
        read, body, headers = _review(study, Dose=dose)
        assert read["prediction"]["runs"] == 1
        assert read["confirmation"] is None
        assert read["confirmation_reason"] == (
            "factor_units_differ" if dose == "6" else "unsupported_precision"
        )
        refused = study.client.post(path, json=body, headers=headers)
        assert refused.json()["detail"]["code"] == "confirmation_unavailable"
        if dose != "6":
            with Session(study.engine) as db:
                unit_id = db.scalars(select(Unit.id).where(Unit.symbol == "g/L")).one()
            study.write(
                "PUT",
                "/factors",
                {
                    "factors": [
                        {
                            "id": body["setting"][0].split(":")[0],
                            "unit_id": str(unit_id),
                            "dimensionless": False,
                        }
                    ]
                },
            )
    assert _history(study) == []


@pytest.mark.reference
@pytest.mark.parametrize("study", ["log"], indirect=True)
def test_log_prediction_retains_reporting_units_and_withholds_a_nonpositive_result(
    study, scalar_fixture
):
    _seed_noisy(study)
    read, body, headers = _review(study, Dose="6")
    item = _commit(study, body, headers)
    review = item["original"]["confirmation"]
    assert review["scale"] == "log"
    assert review["output_unit"]["symbol"] == "g/L"
    assert (
        review["spec_version_id"]
        == _versions(study.client, study.experiment_id)["Peak"]["active_spec"]["id"]
    )
    low, high = read["prediction"]["prediction"]
    assert 0 < low < read["prediction"]["estimate"] < high
    run = _draft(study)
    _bind(study, item["unit_id"], run)
    _publish(study, scalar_fixture.root, run, 0)
    [check] = _history(study)
    assert check["reason"] == "non_positive_response"
    assert check["inside"] is None


def test_upload_to_a_committed_unit_compares_the_published_result(study, monkeypatch, tmp_path):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    _seed_noisy(study)
    original, body, headers = _review(study, Dose="6")
    item = _commit(study, body, headers)
    queued = _destination_upload(
        study.client,
        str(study.experiment_id),
        item["unit_id"],
        content=b"Time (h),Glucose (g/L)\n0,1\n1,2\n",
    )
    assert queued.status_code == 202, queued.text
    with Session(study.engine) as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    [bound] = _history(study)
    assert bound["run_id"] is not None
    assert bound["status"] == "awaiting_result"
    study.refresh([bound["run_id"]])
    [check] = _history(study)
    assert check["original"] == original
    assert check["status"] == "compared"
    assert check["observed"] == 2


def test_zero_variance_fit_withholds_confirmation_and_returns_409(study):
    study.refresh(study.run_ids)
    read, body, headers = _review(study, Dose="6")
    assert read["prediction"]["prediction"] is None
    assert read["confirmation"] is None
    assert read["confirmation_reason"] == "no_measurable_residual_variation"
    refused = study.client.post(study.root + PATH, json=body, headers=headers)
    assert refused.status_code == 409
    assert refused.json()["detail"] == {
        "code": "confirmation_unavailable",
        "reason": "no_measurable_residual_variation",
    }
