"""Preview contracts: bounds, closed DTOs, admission and zero writes."""

import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from time import monotonic, sleep
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.clock import utc_now
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    Job,
    MeasurementType,
    PreviewJob,
    ResponseJob,
    ScientificBlob,
    ScientificInputManifest,
    ScientificPreparationAdmission,
    ScientificStorageReservation,
)
from app.schemas.response_preview import ResponsePreview, ResponsePreviewRequest
from app.services import response_preview as service
from app.services.response_preview import cancel_preview, preview_refusal, release_preview_payload
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_admission import (
    AdmissionRefused,
    PREPARATION_CONCURRENT_LIMITS,
    admit_preparation,
    expire_preparations,
)
from app.services.scientific_methods import Outcome
from app.workers import job_queue, preview_control
from app.workers.job_loop import JobReaper
from app.workers.job_queue import JobRefused, transact
from app.workers.preview_control import storage_refusal_code

from tests.preview_fixtures import (
    _STORE_PAYLOAD,
    _admit,
    _age_admissions,
    _claim_with_backend,
    _consume,
    _consume_on_first_poll,
    _on_first_poll,
    _only_preview,
    _post,
    _rows,
    claim_preview,
    preview_job,
    previewable as previewable,
    publish_undecodable,
    unanswered_budget as unanswered_budget,
)
from tests.response_fixtures import _spec, responses as responses


SPEC = {
    "input": {"metric_id": str(uuid4()), "source_kind": "measurements"},
    "calculation": {"method": "max:v1"},
    "output": {"unit_id": str(uuid4())},
}
DOMAIN_TABLES = (
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    ExperimentResponseResult,
    ResponseJob,
    AnalysisRun,
    AnalysisResult,
    ScientificInputManifest,
    ScientificBlob,
    ScientificStorageReservation,
)
_CLAIM_TIMES = ("claimed_at", "lease_expires_at", "sql_deadline_at", "wall_deadline_at")
HOUR = timedelta(hours=1)


def test_a_preview_can_never_report_itself_as_committed_or_carry_extra_identities():
    identity = uuid4()
    payload = {
        "study": {"experiment_id": identity, "record_revision": "1", "context_revision": "1"},
        "spec_digest": "a" * 64,
        "plan_registration_id": identity,
        "input_digest": "b" * 64,
        "context_digest": "c" * 64,
        "sources": (),
        "snapshot": {
            "workspace_id": identity,
            "run_id": identity,
            "run_revision": "1",
            "run_origin_ts_utc": None,
            "run_origin_kind": None,
            "catalogue_fingerprint": "d" * 64,
            "catalogue_epoch": 1,
            "plan": {
                "schema_version": 2,
                "plan_digest": "e" * 64,
                "catalogue_digest": "d" * 64,
                "reviewer": "Synthetic fixture author",
                "reviewed_at": datetime.now(timezone.utc),
                "consumed_approval": {
                    "metric_id": identity,
                    "canonical_unit_id": identity,
                    "absent_unit": "withhold",
                    "source_unit_ids": [],
                    "rationale": "Synthetic metric",
                },
            },
            "spec": SPEC,
            "metric": {},
            "units": (),
            "acquisition": None,
            "acquisition_reason": None,
            "eligible_acquisition_count": 0,
            "output_unit_reason": None,
            "window": {"kind": "all"},
            "selected_count": 1,
            "resolver_exclusions": {},
            "result": {
                "run_id": identity,
                "method": "max:v1",
                "outcome": Outcome.VALUE,
                "value": 1.0,
                "accounting": {
                    "quality_excluded": 0, "missing_value": 0, "untimed": 0,
                    "outside_window": 0, "non_finite": 0, "included": 1,
                },
                "origin_ids": (),
                "evaluator_version": 1,
                "implementation_digest": "f" * 64,
            },
            "runtime_python": "3.13",
            "runtime_implementation": "CPython",
            "resolver_implementation_digest": "f" * 64,
        },
    }
    assert ResponsePreview.model_validate(payload).committed is False
    with pytest.raises(ValidationError) as committed:
        ResponsePreview.model_validate({**payload, "committed": True})
    assert [error["loc"] for error in committed.value.errors()] == [("committed",)]
    with pytest.raises(ValidationError) as extra:
        ResponsePreview.model_validate({**payload, "analysis_run_id": str(uuid4())})
    assert [(error["loc"], error["type"]) for error in extra.value.errors()] == [
        (("analysis_run_id",), "extra_forbidden")
    ]


def test_the_request_names_exactly_one_run_and_one_closed_spec():
    request = ResponsePreviewRequest(run_id=uuid4(), spec=SPEC)
    assert request.spec.selection.quality == ("good",)
    with pytest.raises(ValidationError):
        ResponsePreviewRequest(run_id=uuid4(), spec=SPEC, receipt_id=str(uuid4()))
    with pytest.raises(ValidationError):
        ResponsePreviewRequest(run_id=uuid4(), spec=SPEC, workspace_id=str(uuid4()))


@pytest.mark.parametrize(
    ("raised", "code"),
    [
        ("retained_observation_limit", "preview_input_limit"),
        ("retained_snapshot_timeout", "preview_deadline_exceeded"),
        ("retained_context_limit", "preview_payload_too_large"),
        ("retained_record_limit", "preview_payload_too_large"),
        ("retained_source_limit", "preview_payload_too_large"),
        ("retained_catalogue_unapproved", "preview_catalogue_changed"),
        ("retained_accounting_mismatch", "preview_internal_error"),
    ],
)
def test_shared_core_refusals_map_onto_closed_preview_codes(raised, code):
    assert storage_refusal_code(RetainedStorageError(raised)) == code


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("preview_deadline_exceeded", 504),
        ("preview_runtime_unavailable", 503),
        ("preview_busy", 503),
        ("preview_input_limit", 413),
        ("preview_payload_too_large", 413),
        ("preview_cancelled", 499),
        ("preview_plan_changed", 409),
        ("preview_catalogue_changed", 409),
        ("preview_internal_error", 500),
    ],
)
def test_every_refusal_is_uncacheable_and_carries_only_its_code(code, status):
    refusal = preview_refusal(code)
    assert refusal.status == status
    assert refusal.detail == {"code": code}
    assert refusal.headers["Cache-Control"] == "private, no-store"


def _can_admit(fixture) -> bool:
    with Session(fixture.engine) as db:
        try:
            admit_preparation(
                db,
                workspace_id=fixture.actor.active_workspace.id,
                principal_id=fixture.actor.id,
                ttl_seconds=FAMILY_POLICIES["preview"].wall_deadline_seconds,
            )
        except AdmissionRefused as refused:
            assert refused.code == "preparation_concurrency_exceeded"
            return False
        finally:
            db.rollback()
    return True


def _admissions(engine) -> list[ScientificPreparationAdmission]:
    with Session(engine) as db:
        return list(db.scalars(select(ScientificPreparationAdmission)).all())


def _fail(engine, claim, *, backend_confirmed=True) -> str:
    return transact(
        engine,
        lambda db: job_queue.release(
            db, claim, "preview_internal_error", backend_confirmed=backend_confirmed
        ),
    )


def _release(fixture, job_id):
    with Session(fixture.engine) as db:
        outcome = release_preview_payload(db, fixture.actor, job_id)
        db.commit()
    return outcome


@pytest.mark.integration
def test_no_consumer_inside_the_original_deadline_is_a_bounded_structured_refusal(
    previewable, unanswered_budget
):
    before = {model: _rows(previewable.engine, model) for model in DOMAIN_TABLES}
    started = monotonic()
    response = _post(previewable)
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == {"code": "preview_runtime_unavailable"}
    assert response.headers["Cache-Control"] == "private, no-store"
    # The lower bound is the contract: the route waits out its whole budget before
    # refusing. The ceiling only proves the wait is bounded, so it is loose enough to
    # survive a loaded worker rather than pinning a schedule.
    elapsed = monotonic() - started
    assert unanswered_budget <= elapsed < 60
    preview, job = _only_preview(previewable.engine), preview_job(previewable.engine)
    assert (job.state, job.attempt_count, job.receipt_id) == ("cancelled", 0, None)
    assert preview.payload is None
    (admission,) = _admissions(previewable.engine)
    assert admission.finished_at is not None
    assert preview.deadline_at - admission.admitted_at == timedelta(seconds=unanswered_budget)

    assert {model: _rows(previewable.engine, model) for model in DOMAIN_TABLES} == before
    assert _rows(previewable.engine, PreviewJob) == 1


@pytest.mark.integration
def test_a_specification_the_trusted_plan_does_not_cover_is_refused_before_dispatch(
    previewable,
):
    unapproved = _spec(previewable.catalogue)
    unapproved["input"]["metric_id"] = str(uuid4())
    metric = _post(previewable, spec=unapproved)
    assert metric.status_code == 409
    assert metric.json()["detail"] == {"code": "metric_not_approved"}
    unapproved_unit = _spec(previewable.catalogue)
    unapproved_unit["output"] = {"unit_id": str(uuid4())}
    conversion = _post(previewable, spec=unapproved_unit)
    assert conversion.status_code == 409
    assert conversion.json()["detail"] == {"code": "output_conversion_not_approved"}
    assert _rows(previewable.engine, Job) == 0
    assert _rows(previewable.engine, ScientificPreparationAdmission) == 0


@pytest.mark.integration
def test_a_dimensionless_specification_is_refused_before_admission(previewable):
    dimensionless = _spec(previewable.catalogue)
    dimensionless["output"] = {"unit_id": None, "dimensionless": True}
    refused = _post(previewable, spec=dimensionless)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "dimensionless_unsupported", "pointer": "/spec/output/dimensionless",
    }
    assert refused.headers["Cache-Control"] == "private, no-store"
    assert _rows(previewable.engine, Job) == 0
    assert _rows(previewable.engine, ScientificPreparationAdmission) == 0


@pytest.mark.integration
def test_a_foreign_run_and_a_foreign_binding_are_both_a_generic_not_found(previewable):
    hidden = _post(previewable, run_id=uuid4())
    assert hidden.status_code == 404 and hidden.json()["detail"]["code"] == "not_found"
    bound = _spec(previewable.catalogue)
    bound["input"]["acquisition_selection"] = {
        "policy": "explicit_per_run:v1",
        "bindings": [{"run_id": str(previewable.run_id), "acquisition_id": str(uuid4())}],
    }
    assert _post(previewable, spec=bound).status_code == 404
    other_run = _spec(previewable.catalogue)
    other_run["input"]["acquisition_selection"] = {
        "policy": "explicit_per_run:v1",
        "bindings": [{"run_id": str(uuid4()), "acquisition_id": str(uuid4())}],
    }
    assert _post(previewable, spec=other_run).status_code == 404
    assert _rows(previewable.engine, Job) == 0


@pytest.mark.integration
def test_an_oversized_request_is_refused_before_it_is_parsed(previewable):
    spec = _spec(previewable.catalogue)
    spec["input"]["acquisition_selection"] = {
        "policy": "explicit_per_run:v1",
        "bindings": [
            {"run_id": str(uuid4()), "acquisition_id": str(uuid4())} for _ in range(1000)
        ],
    }
    response = _post(previewable, spec=spec)
    assert response.status_code == 413
    assert response.json()["detail"] == {"code": "preview_request_too_large"}
    assert _rows(previewable.engine, Job) == 0


@pytest.mark.integration
def test_a_preview_the_route_cancelled_releases_nothing(previewable, unanswered_budget):
    assert _post(previewable).status_code == 503
    job = preview_job(previewable.engine)
    assert _release(previewable, job.id) == (None, "preview_cancelled")
    with Session(previewable.engine) as db:
        cancel_preview(db, job.workspace_id, job.id)
        db.commit()
    assert _release(previewable, job.id) == (None, "preview_cancelled")
    assert _only_preview(previewable.engine).payload is None


@pytest.mark.integration
def test_an_unclaimed_preview_never_locks_a_principal_out_of_preparations(
    previewable, unanswered_budget
):
    for _ in range(PREPARATION_CONCURRENT_LIMITS["principal"]):
        assert _post(previewable).status_code == 503
    assert _rows(previewable.engine, PreviewJob) == 2
    assert _can_admit(previewable)


@pytest.mark.integration
@pytest.mark.parametrize(("state", "holds"), [("queued", False), ("running", False), ("backend", True)])
def test_past_its_deadline_only_a_registered_backend_holds_a_slot_until_the_reaper_frees_it(
    previewable, backdate_row, state, holds
):
    engine = previewable.engine
    limit = PREPARATION_CONCURRENT_LIMITS["principal"]
    _admit(previewable, limit, age=HOUR)
    claims = {
        "queued": list,
        "running": lambda: [claim_preview(engine) for _ in range(limit)],
        "backend": lambda: _claim_with_backend(engine),
    }[state]()
    assert _can_admit(previewable) is not holds
    for claim in claims:
        backdate_row("jobs", claim.job_id, HOUR, *_CLAIM_TIMES)
    JobReaper(engine, []).run_once()
    assert _can_admit(previewable)
    assert [preview_job(engine, claim.job_id).state for claim in claims] == ["failed"] * len(claims)


@pytest.mark.integration
def test_an_ended_preview_gives_its_preparation_slot_back_before_the_ttl(previewable, tmp_path):
    _admit(previewable, PREPARATION_CONCURRENT_LIMITS["principal"])
    assert not _can_admit(previewable)
    for _ in range(PREPARATION_CONCURRENT_LIMITS["principal"]):
        assert _consume(previewable, tmp_path).state == "succeeded"
    admissions = _admissions(previewable.engine)
    assert len(admissions) == 2
    assert all(admission.finished_at is not None for admission in admissions)
    assert all(admission.expires_at > utc_now() for admission in admissions)
    _admit(previewable)
    assert _rows(previewable.engine, PreviewJob) == 3


@pytest.mark.integration
def test_a_preview_whose_backend_is_unconfirmed_keeps_its_preparation_slot(previewable):
    engine = previewable.engine
    _admit(previewable, PREPARATION_CONCURRENT_LIMITS["principal"])
    for claim in _claim_with_backend(engine):
        assert _fail(engine, claim, backend_confirmed=False) == "failed"
    assert [admission.finished_at for admission in _admissions(engine)] == [None, None]
    assert not _can_admit(previewable)


@pytest.mark.integration
def test_a_preview_runs_once_inside_ten_seconds(previewable):
    (job_id,) = _admit(previewable)
    claim = claim_preview(previewable.engine)
    preview = _only_preview(previewable.engine)
    (admission,) = _admissions(previewable.engine)
    assert preview.deadline_at - admission.admitted_at == timedelta(seconds=10)
    assert claim.wall_deadline_at - claim.claimed_at == timedelta(seconds=10)
    assert transact(
        previewable.engine, lambda db: job_queue.release(db, claim, "lease_expired")
    ) == "failed"
    assert claim_preview(previewable.engine) is None
    with Session(previewable.engine) as db:
        assert service.preview_outcome(db, claim.workspace_id, job_id) == (
            "preview_runtime_unavailable"
        )


@pytest.mark.integration
def test_a_preview_claimed_after_its_callers_deadline_refuses_at_once(
    previewable, monkeypatch, tmp_path
):
    def never(*_args, **_kwargs):
        raise AssertionError("the evaluator ran after the caller's deadline")

    monkeypatch.setattr(preview_control, "prepare_scalar_preview", never)
    monkeypatch.setattr(
        service, "_POLICY", replace(FAMILY_POLICIES["preview"], wall_deadline_seconds=1)
    )
    _admit(previewable)
    sleep(1.05)
    job = _consume(previewable, tmp_path)
    assert (job.state, job.error_code) == ("failed", "preview_deadline_exceeded")
    assert _only_preview(previewable.engine).payload is None


@pytest.mark.integration
def test_the_sweep_deletes_ended_previews_and_keeps_one_with_a_backend(
    previewable, backdate_row
):
    engine = previewable.engine
    _admit(previewable, 2)
    (held,) = _claim_with_backend(engine, limit=1)
    assert _fail(engine, held, backend_confirmed=False) == "failed"
    queued = preview_job(engine, next(job for job in _job_ids(engine) if job != held.job_id))
    with Session(engine) as db:
        cancel_preview(db, queued.workspace_id, queued.id)
        db.commit()
    assert transact(engine, expire_preparations) == 0
    assert _rows(engine, PreviewJob) == 2
    with Session(engine) as db:
        _age_admissions(db)
        db.commit()
    for job_id in _job_ids(engine):
        backdate_row("response_previews", job_id, HOUR, "deadline_at")
    transact(engine, expire_preparations)
    assert _job_ids(engine) == [held.job_id]
    assert [admission.job_id for admission in _admissions(engine)] == [held.job_id]
    assert _only_preview(engine).id == held.job_id
    JobReaper(engine, []).run_once()
    JobReaper(engine, []).run_once()
    assert _job_ids(engine) == []


@pytest.mark.integration
def test_a_preview_still_calculating_at_its_deadline_answers_deadline_exceeded(
    previewable, unanswered_budget, monkeypatch
):
    _on_first_poll(monkeypatch, lambda: claim_preview(previewable.engine))
    response = _post(previewable)
    assert response.status_code == 504, response.text
    assert response.json()["detail"] == {"code": "preview_deadline_exceeded"}
    job, preview = preview_job(previewable.engine), _only_preview(previewable.engine)
    assert (job.state, job.attempt_count) == ("running", 1)
    assert job.cancel_requested_at is not None
    assert preview.payload is None


@pytest.mark.integration
def test_a_caller_whose_queued_preview_was_swept_gets_the_unanswered_refusal(
    previewable, unanswered_budget, monkeypatch, backdate_row
):
    def sweep_the_queued_preview():
        job = preview_job(previewable.engine)
        backdate_row("response_previews", job.id, HOUR, "deadline_at")
        transact(previewable.engine, expire_preparations)

    _on_first_poll(monkeypatch, sweep_the_queued_preview)
    response = _post(previewable)
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == {"code": "preview_runtime_unavailable"}
    assert _job_ids(previewable.engine) == []


@pytest.mark.integration
def test_the_sweep_deletes_a_preview_its_caller_left_queued(previewable, backdate_row):
    engine = previewable.engine
    (job_id,) = _admit(previewable)
    backdate_row("response_previews", job_id, HOUR, "deadline_at")
    transact(engine, expire_preparations)
    assert _job_ids(engine) == []
    assert _rows(engine, PreviewJob) == 0
    assert _admissions(engine) == []


def _job_ids(engine) -> list:
    with Session(engine) as db:
        return list(db.scalars(select(Job.id).order_by(Job.enqueue_order)).all())


@pytest.mark.integration
def test_the_database_refuses_to_rewrite_a_preview_identity(previewable):
    (job_id,) = _admit(previewable)
    for column, value in (
        ("deadline_at", "now() + interval '1 hour'"),
        ("request_digest", f"'{'a' * 64}'"),
        ("run_id", f"'{uuid4()}'"),
    ):
        with Session(previewable.engine) as db:
            with pytest.raises(IntegrityError, match="identity is immutable"):
                db.execute(
                    text(f"UPDATE response_previews SET {column} = {value} WHERE id = :id"),
                    {"id": job_id},
                )
            db.rollback()


@pytest.mark.integration
def test_the_database_stores_a_payload_only_while_the_job_runs(previewable):
    (job_id,) = _admit(previewable)
    with Session(previewable.engine) as db:
        with pytest.raises(IntegrityError, match="while its job runs"):
            db.execute(_STORE_PAYLOAD, {"payload": "{}", "id": job_id})
        db.rollback()


@pytest.mark.integration
def test_a_prepared_preview_is_withheld_while_its_backend_is_registered(previewable):
    engine = previewable.engine
    (job_id,) = _admit(previewable)
    (claim,) = _claim_with_backend(engine)
    publish_undecodable(engine, claim, backend_confirmed=False)
    assert _release(previewable, job_id) == (None, "preview_internal_error")
    assert _only_preview(engine).payload is None


@pytest.mark.integration
@pytest.mark.core
@pytest.mark.parametrize("superseded", [True, False], ids=["superseded", "killed"])
def test_a_preview_claim_that_lost_its_lease_publishes_nothing(
    previewable, backdate_row, monkeypatch, tmp_path, superseded
):
    engine = previewable.engine
    publish, beat = preview_control.publish_preview, job_queue.heartbeat
    refusals, successors = [], []
    beating, stalled = threading.Lock(), threading.Event()

    def beat_until_stalled(db, claim):
        with beating:
            return None if stalled.is_set() else beat(db, claim)

    def lose_lease_first(db, claim, preview):
        # A heartbeat holding the job row deadlocks the backdate's trigger lift or hides
        # the row from the reaper, so the worker stops beating first (#2373).
        with beating:
            stalled.set()
        backdate_row("jobs", claim.job_id, HOUR, *_CLAIM_TIMES)
        assert transact(engine, job_queue.reap) == 1
        if superseded:
            backdate_row("jobs", claim.job_id, HOUR, "run_after")
            successors.append(claim_preview(engine))
        try:
            publish(db, claim, preview)
        except JobRefused as refused:
            refusals.append(refused.code)
            raise

    def end_successor():
        for successor in successors:
            assert _fail(engine, successor) == "failed"

    monkeypatch.setattr(job_queue, "heartbeat", beat_until_stalled)
    monkeypatch.setattr(preview_control, "publish_preview", lose_lease_first)
    monkeypatch.setattr(
        service, "_POLICY", replace(FAMILY_POLICIES["preview"], max_attempts=2 if superseded else 1)
    )
    _consume_on_first_poll(monkeypatch, previewable, tmp_path, then=end_successor)
    response = _post(previewable)

    job, preview = preview_job(engine), _only_preview(engine)
    assert refusals == ["lease_lost"], f"the job ended {job.state} with {job.error_code}"
    if superseded:
        assert response.status_code == 500, response.text
        assert response.json() == {"detail": {"code": "preview_internal_error"}}
    else:
        assert response.status_code == 503, response.text
        assert response.json() == {"detail": {"code": "preview_runtime_unavailable"}}
    assert job.state == "failed"
    assert preview.payload is None and preview.payload_bytes is None
    assert _release(previewable, job.id) == (None, "preview_internal_error")


@pytest.mark.integration
def test_the_reaper_ends_a_preview_whose_worker_is_gone(previewable, backdate_row):
    engine = previewable.engine
    _admit(previewable)
    (claim,) = _claim_with_backend(engine)
    backdate_row("jobs", claim.job_id, HOUR, *_CLAIM_TIMES)
    JobReaper(engine, []).run_once()
    job = preview_job(engine)
    assert (job.state, job.error_code, job.backend_pid) == ("failed", "lease_expired", None)
    (admission,) = _admissions(engine)
    assert admission.finished_at is not None


@pytest.mark.integration
def test_a_successful_preview_reaches_its_caller_exactly_once(
    previewable,
    monkeypatch,
    tmp_path,
):
    engine = previewable.engine
    stored = []

    def stored_payload():
        preview = _only_preview(engine)
        assert preview.payload is not None, "the payload is waiting for its caller"
        assert preview_job(engine).state == "succeeded"
        assert _admissions(engine)[0].finished_at is not None
        stored.append(preview.payload)

    _consume_on_first_poll(monkeypatch, previewable, tmp_path, then=stored_payload)
    response = _post(previewable)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["committed"] is False and body["kind"] == "response_preview"
    assert body["snapshot"] == stored[0]["snapshot"]
    assert response.headers["Cache-Control"] == "private, no-store"
    taken = _only_preview(engine)
    assert taken.payload is None and taken.payload_bytes is None
    assert _release(previewable, taken.id) == (None, "preview_internal_error")


@pytest.mark.integration
def test_a_catalogue_changed_since_plan_approval_is_a_conflict_naming_the_catalogue(
    previewable, monkeypatch, tmp_path
):
    """A stale approved catalogue digest used to reach the caller as a bare 500."""

    engine = previewable.engine
    with Session(engine) as db:
        db.add(
            MeasurementType(
                id=uuid4(),
                code="synthetic_yield",
                name="Synthetic yield",
                data_type="numeric",
                default_unit_id=previewable.catalogue["unit_id"],
                is_active=True,
                is_reviewed=True,
                current_version=1,
            )
        )
        db.commit()
    _consume_on_first_poll(monkeypatch, previewable, tmp_path)
    response = _post(previewable)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {"code": "preview_catalogue_changed"}
    assert _only_preview(engine).payload is None
    assert _admissions(engine)[0].finished_at is not None


@pytest.mark.integration
def test_an_unmapped_storage_refusal_is_an_internal_error_with_its_code_logged(
    previewable, monkeypatch, tmp_path, caplog
):
    def refuse(*_args, **_kwargs):
        raise RetainedStorageError("retained_accounting_mismatch")

    monkeypatch.setattr(preview_control, "prepare_scalar_preview", refuse)
    _consume_on_first_poll(monkeypatch, previewable, tmp_path)
    with caplog.at_level("WARNING", logger=preview_control.__name__):
        response = _post(previewable)
    assert response.status_code == 500, response.text
    assert response.json()["detail"] == {"code": "preview_internal_error"}
    records = [r for r in caplog.records if r.name == preview_control.__name__]
    assert [record.getMessage() for record in records] == [
        (
            f"Preview {_only_preview(previewable.engine).id} refused by retained storage:"
            " retained_accounting_mismatch"
        )
    ]
