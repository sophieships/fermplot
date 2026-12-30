"""Prepared Effects evidence retained by the completion command."""

from uuid import UUID, uuid4

import pytest
from psycopg.errors import LockNotAvailable
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot
from app.api.endpoints import experiment_lifecycle as lifecycle_routes
from app.db import transaction_budget
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    CommandReceipt,
    Experiment,
    ExperimentCompletionScalarPin,
    ExperimentCompletionSnapshot,
    ResponseJob,
    Run,
)
from app.models.effects_captures import ExperimentCompletionEffectsPin, ExperimentEffectsCapture
from app.schemas.experiment_lifecycle import CompletionEffectsOutcome
from app.schemas.prepared_study import PreparedSelection
from app.services import completion_responses, experiment_lifecycle
from app.services.effects.retained import captures as effects_captures
from app.services.effects.retained import inputs as study_effects_inputs
from app.services.scientific_admission import admit_preparation, finish_preparation
from tests.analysis_plan_fixtures import study as study
from tests.planning_fixtures import _transition
from tests.response_fixtures import _etag, _experiment_with_runs, _put_responses, _spec, _versions
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_effects_captures_api import _complete, _completion

pytestmark = pytest.mark.integration

_COMPLETION = {
    "action": "complete",
    "conclusion": "Retained Effects",
    "acknowledge_incomplete": True,
    "reason": "Reference has no result",
}


def _request(study):
    return study.root + "/transitions", {
        "Idempotency-Key": str(uuid4()),
        "If-Match": _etag(study.client, study.experiment_id),
    }


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_completion_fits_once_outside_the_transaction_budget_and_replays(study, monkeypatch):
    elapsed = fits = 0
    fit = study_effects_inputs.study_effects

    def fit_after_clock_jump(*args, **kwargs):
        nonlocal elapsed, fits
        elapsed += 3600
        fits += 1
        return fit(*args, **kwargs)

    monkeypatch.setattr(transaction_budget, "monotonic", lambda: elapsed)
    monkeypatch.setattr(study_effects_inputs, "study_effects", fit_after_clock_jump)
    path, headers = _request(study)

    answer = study.client.post(path, json=_COMPLETION, headers=headers)

    assert answer.status_code == 200, answer.text
    (capture,) = _completion(study)["effects_captures"]
    assert capture["response"]["outcome"] == "fitted"
    assert fits == 1

    def unexpected_preparation(*args, **kwargs):
        pytest.fail("Replaying a completion started Effects preparation")

    monkeypatch.setattr(lifecycle_routes, "prepare_completion_effects", unexpected_preparation)
    replay = study.client.post(path, json=_COMPLETION, headers=headers)
    assert replay.status_code == 200, replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json() == answer.json()


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_completion_refuses_changed_inputs_and_accepts_retry_with_same_key(study, monkeypatch):
    path, headers = _request(study)
    fit = study_effects_inputs.study_effects

    def fit_then_rename_run(*args, **kwargs):
        result = fit(*args, **kwargs)
        with Session(study.engine) as db, db.begin():
            db.get_one(Run, study.run_ids[0]).name = "Renamed during preparation"
        return result

    with monkeypatch.context() as patch:
        patch.setattr(study_effects_inputs, "study_effects", fit_then_rename_run)
        refused = study.client.post(path, json=_COMPLETION, headers=headers)

    assert refused.status_code == 409, refused.text
    assert refused.json() == {"detail": {"code": "inputs_changed"}}
    assert refused.headers["Retry-After"] == "1"
    receipt = select(CommandReceipt.id).where(
        CommandReceipt.idempotency_key == headers["Idempotency-Key"]
    )
    with Session(study.engine) as db:
        assert db.get_one(Experiment, study.experiment_id).status == "active"
        for model in (
            ExperimentCompletionSnapshot,
            ExperimentCompletionScalarPin,
            ExperimentCompletionEffectsPin,
            ExperimentEffectsCapture,
        ):
            assert (
                db.scalars(select(model).filter_by(experiment_id=study.experiment_id)).all() == []
            )
        assert db.scalars(receipt).all() == []

    retried = study.client.post(path, json=_COMPLETION, headers=headers)

    assert retried.status_code == 200, retried.text
    (capture,) = _completion(study)["effects_captures"]
    assert capture["response"]["outcome"] == "fitted"
    with Session(study.engine) as db:
        assert str(db.scalars(receipt).one()) == retried.json()["receipt_id"]


@pytest.mark.parametrize(
    ("study", "has_response"),
    [("raw", False), (("raw", "descriptive", "seeded"), True)],
    indirect=["study"],
)
def test_completion_takes_an_admission_slot_only_for_effects(study, has_response):
    if not has_response:
        response_id = _versions(study.client, study.experiment_id)["Peak"]["id"]
        study.write("PUT", "/responses", {"responses": [{"id": response_id, "retire": True}]})
    with Session(study.engine) as db, db.begin():
        tokens = [
            admit_preparation(
                db,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                principal_id=DEVELOPER_USER_ID,
                ttl_seconds=60,
            ).token
            for _ in range(2)
        ]

    try:
        path, headers = _request(study)
        answer = study.client.post(path, json=_COMPLETION, headers=headers)

        if has_response:
            assert answer.status_code == 429, answer.text
            assert answer.json()["detail"]["code"] == "preparation_concurrency_exceeded"
        else:
            assert answer.status_code == 200, answer.text
            assert _completion(study)["effects_captures"] == []
    finally:
        with Session(study.engine) as db, db.begin():
            for token in tokens:
                finish_preparation(db, token)


def test_completion_returns_the_revision_refusal_before_effects_admission(study, monkeypatch):
    def unexpected_admission(*args, **kwargs):
        pytest.fail("A stale revision took a preparation slot")

    monkeypatch.setattr(PreparationSlot, "acquire", unexpected_admission)
    path, headers = _request(study)
    headers["If-Match"] = f'"experiment:{study.experiment_id}:1"'

    answer = study.client.post(path, json=_COMPLETION, headers=headers)

    assert answer.status_code == 412, answer.text
    assert answer.json()["detail"]["code"] == "precondition_failed"


def test_reopen_never_prepares_effects(study, monkeypatch):
    _complete(study, acknowledge_incomplete=True, reason="Completion reviewed")

    def unexpected_preparation(*args, **kwargs):
        pytest.fail("Reopening a study started Effects preparation")

    monkeypatch.setattr(lifecycle_routes, "prepare_completion_effects", unexpected_preparation)
    monkeypatch.setattr(PreparationSlot, "acquire", unexpected_preparation)
    study.write("POST", "/transitions", {"action": "reopen", "reason": "Review evidence"})
    assert study.client.get(study.root).json()["status"] == "active"


def _completion_evidence(db, snapshot_id, capture_id):
    snapshot = db.get_one(ExperimentCompletionSnapshot, snapshot_id)
    capture = (
        db.execute(
            select(ExperimentEffectsCapture.__table__).where(
                ExperimentEffectsCapture.id == capture_id
            )
        )
        .mappings()
        .one()
    )
    pins = [
        [
            {key: value for key, value in row.items() if key != "snapshot_id"}
            for row in db.execute(
                select(model.__table__)
                .where(model.snapshot_id == snapshot_id)
                .order_by(*model.__table__.primary_key.columns)
            ).mappings()
        ]
        for model in (ExperimentCompletionScalarPin, ExperimentCompletionEffectsPin)
    ]
    return (
        snapshot.context_snapshot,
        snapshot.response_manifest,
        snapshot.digest,
        dict(capture),
        pins,
    )


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_prepared_completion_matches_completion_fitted_in_the_write(study, monkeypatch):
    capture_id = uuid4()
    record_completion = experiment_lifecycle._record_completion
    monkeypatch.setattr(effects_captures, "uuid4", lambda: capture_id)

    def effects_fitted_in_the_write(db, experiment, matrix, _prepared):
        inputs = study_effects_inputs.load_effects_inputs(
            db,
            experiment.workspace_id,
            experiment.id,
            PreparedSelection(),
            prepared=matrix if not matrix.totals.references else None,
        )
        effects = study_effects_inputs.fit_effects(inputs).effects
        (response,) = effects.responses
        assert response.fit is not None
        captures = effects_captures.capture_effects(db, experiment, effects, "completion")
        return [
            CompletionEffectsOutcome(
                response_id=response.response_id, capture_id=captures[response.response_id]
            )
        ]

    baseline = None

    def record_against_baseline(db, context, experiment, body, change_id, prepared):
        nonlocal baseline
        with monkeypatch.context() as patch, db.begin_nested() as before:
            patch.setattr(completion_responses, "_completion_effects", effects_fitted_in_the_write)
            result = record_completion(db, context, experiment, body, change_id, prepared)
            db.flush()
            baseline = _completion_evidence(db, UUID(result["completion_snapshot_id"]), capture_id)
            before.rollback()
        return record_completion(db, context, experiment, body, change_id, prepared)

    monkeypatch.setattr(experiment_lifecycle, "_record_completion", record_against_baseline)
    completed = _complete(study, acknowledge_incomplete=True, reason="Completion reviewed")
    with Session(study.engine) as db:
        assert _completion_evidence(db, UUID(completed["id"]), capture_id) == baseline


def test_experiment_detail_reports_the_warnings_completion_would_refuse(study):
    def warnings():
        """Read the opted-in warnings, checking them against a completion at the same revision."""
        plain = study.client.get(study.root)
        read = study.client.get(study.root, params={"include_completion_warnings": True})
        assert read.status_code == 200, read.text
        found = read.json()["completion_warnings"]
        assert read.json() == {**plain.json(), "completion_warnings": found}
        assert "completion_warnings" not in plain.json()
        assert read.headers["ETag"] == plain.headers["ETag"]
        if found:
            refused = study.client.post(
                study.root + "/transitions",
                json={"action": "complete", "conclusion": "Reviewed"},
                headers={"Idempotency-Key": str(uuid4()), "If-Match": read.headers["ETag"]},
            )
            assert refused.status_code == 409, refused.text
            assert refused.json()["detail"]["reasons"] == found
        return found

    study.refresh(study.run_ids)
    assert warnings() == ["uncomputed_response"]
    study.write("POST", f"/reference-runs/{study.reference_id}/remove", {})
    assert warnings() == []
    peak = _versions(study.client, study.experiment_id)["Peak"]
    spec = peak["active_spec"]["spec"]
    added = [
        {"label": f"Response {position}", "position": position, "is_primary": False, "spec": spec}
        for position in range(1, 5)
    ]
    changed = {**spec, "calculation": {**spec["calculation"], "method": "min:v1"}}
    fifth = {"id": peak["id"], "position": 5, "spec": changed}
    study.write("PUT", "/responses", {"responses": [fifth, *added]})
    assert warnings() == ["stale_response", "uncomputed_response"]
    retired = [
        {"id": item["id"], "retire": True}
        for item in _versions(study.client, study.experiment_id).values()
    ]
    study.write("PUT", "/responses", {"responses": retired})
    assert warnings() == ["no_response_definitions"]


def test_prepared_completion_freezes_all_columns_and_home_reference_coverage(
    responses, monkeypatch
):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, reference_id = _experiment_with_runs(client, engine, runs=3)
    assert _transition(client, experiment_id, {"action": "start"}).status_code == 200
    body = {"action": "complete", "conclusion": "Reviewed all executions."}
    empty = _transition(client, experiment_id, body)
    assert empty.status_code == 409 and empty.json()["detail"]["reasons"] == [
        "no_response_definitions"
    ]
    defined = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {
                    "label": f"Response {index}",
                    "position": index + 1,
                    "is_primary": index == 0,
                    "spec": _spec(catalogue),
                }
                for index in range(5)
            ]
        },
    )
    assert defined.status_code == 200, defined.text
    added = client.post(
        f"/api/experiments/{experiment_id}/reference-runs",
        json={"run_id": str(reference_id), "label": "Prior batch", "position": 1},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
    )
    assert added.status_code == 200, added.text
    with Session(engine) as db:
        db.get_one(Run, run_ids[-1]).status = "archived"
        db.commit()
    incomplete = _transition(client, experiment_id, body)
    assert incomplete.status_code == 409 and incomplete.json()["detail"]["reasons"] == [
        "uncomputed_response"
    ]
    for request in ({**body, "acknowledge_incomplete": True}, {**body, "reason": "Pending"}):
        assert _transition(client, experiment_id, request).status_code == 409
    original = completion_responses.prepare_study
    locked = []

    def check_concurrent_locks(db, *args, **kwargs):
        if db.scalar(text("SHOW transaction_read_only")) == "on":
            return original(db, *args, **kwargs)
        with engine.connect() as other:
            for statement, values in (
                (
                    "SELECT id FROM experiments WHERE id=:id FOR UPDATE NOWAIT",
                    {"id": experiment_id},
                ),
                ("SELECT id FROM runs WHERE id=:id FOR UPDATE NOWAIT", {"id": reference_id}),
                (
                    "SELECT id FROM experiment_response_definitions WHERE experiment_id=:id FOR UPDATE NOWAIT",
                    {"id": experiment_id},
                ),
                ("SELECT id FROM active_pilot_catalogue_plan WHERE id=1 FOR UPDATE NOWAIT", {}),
            ):
                with pytest.raises(DBAPIError) as caught:
                    other.execute(text(statement), values)
                assert isinstance(caught.value.orig, LockNotAvailable)
                other.rollback()
                locked.append(statement)
        return original(db, *args, **kwargs)

    monkeypatch.setattr(completion_responses, "prepare_study", check_concurrent_locks)
    completed = _transition(
        client,
        experiment_id,
        {**body, "acknowledge_incomplete": True, "reason": "Documented missing preparation."},
    )
    assert completed.status_code == 200, completed.text
    assert len(locked) == 4
    listed = client.get(f"/api/experiments/{experiment_id}/completion-snapshots").json()
    assert listed["total"] == 1 and "response_manifest" not in listed["snapshots"][0]
    snapshot_id = listed["snapshots"][0]["id"]
    detail = client.get(
        f"/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}"
    ).json()
    manifest = detail["response_manifest"]
    assert manifest["incomplete_reasons"] == ["uncomputed_response"]
    assert len(manifest["matrix"]["responses"]) == 5
    assert len(manifest["matrix"]["rows"]) == 4
    assert {row["id"] for row in manifest["matrix"]["rows"]} == set(
        map(str, [*run_ids, reference_id])
    )
    assert detail["scalar_pins"]["total"] == 0
    with Session(engine) as db:
        assert db.query(ExperimentCompletionSnapshot).count() == 1
        assert db.query(ExperimentCompletionScalarPin).count() == 0
        assert db.query(ResponseJob).count() == 0
