"""Contained preview contracts: bounds, closed DTOs, framing, admission and zero writes."""

import os
import threading
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, text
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
    MeasurementType,
    ResponseJob,
    ScientificBlob,
    ScientificInputManifest,
    ScientificPreparationAdmission,
    ScientificPreviewAttempt,
    ScientificStorageReservation,
)
from app.schemas.response_preview import (
    PREVIEW_PAYLOAD_BYTES,
    PreviewChildFailure,
    PreviewClaim,
    PreviewDescriptor,
    ResponsePreview,
    ResponsePreviewRequest,
)
from app.services import response_preview, response_preview as service
from app.services.response_preview import cancel_preview, preview_refusal, release_preview_payload
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_admission import (
    AdmissionRefused,
    PREPARATION_CONCURRENT_LIMITS,
    admit_preparation,
    expire_preparations,
)
from app.services.scientific_methods import Outcome
from app.workers import preview_child, preview_supervisor
from app.workers.preview_child import _read_bounded_line, run_preview
from app.workers.preview_control import (
    PreviewGuard,
    claim_next_preview,
    finalize_preview,
    record_preview_child,
    storage_refusal_code,
)
from app.workers import child_process
from app.workers.process_identity import HostIdentity
from app.workers.response_control import AttemptRefused
from app.workers.response_watchdog import ResponseWatchdog

from tests.preview_fixtures import (
    _admit,
    _age_admissions,
    _claim_with_backend,
    _claim_with_child,
    _post,
    _rows,
    previewable as previewable,
)
from tests.response_fixtures import _spec, clock_after, responses as responses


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


FROZEN_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _claim(seconds: float = 10, *, now: datetime | None = None) -> PreviewClaim:
    return PreviewClaim(
        preview_id=uuid4(),
        admission_id=uuid4(),
        token=uuid4(),
        workspace_id=uuid4(),
        experiment_id=uuid4(),
        run_id=uuid4(),
        deadline_at=(now or datetime.now(timezone.utc)) + timedelta(seconds=seconds),
    )


@pytest.fixture
def unanswered_budget(monkeypatch) -> int:
    """Shorten the budget a route waits out when no consumer ever claims its preview."""
    monkeypatch.setattr(
        response_preview, "_POLICY", replace(FAMILY_POLICIES["preview"], wall_deadline_seconds=1)
    )
    return 1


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
                "schema_version": 1,
                "plan_digest": "e" * 64,
                "catalogue_digest": "d" * 64,
                "reviewer": "Synthetic fixture author",
                "reviewed_at": datetime.now(timezone.utc),
                "consumed_approval": {
                    "metric_id": identity,
                    "canonical_unit_id": None,
                    "dimensionless": True,
                    "source_unit_ids": [],
                    "rationale": "Synthetic dimensionless metric",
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


def test_the_child_descriptor_carries_no_scientific_payload():
    descriptor = PreviewDescriptor(
        claim=_claim(), storage_root="/srv/storage", address_space_bytes=1024**3
    )
    assert set(descriptor.claim.model_dump()) == {
        "preview_id",
        "admission_id",
        "token",
        "workspace_id",
        "experiment_id",
        "run_id",
        "deadline_at",
    }
    with pytest.raises(ValidationError):
        PreviewDescriptor(
            claim=_claim(), storage_root="/srv", address_space_bytes=1024, spec=SPEC
        )


def test_the_guard_refuses_on_cancellation_and_on_the_original_deadline():
    stop = threading.Event()
    guard = PreviewGuard(None, _claim(), stop=stop, deadline_monotonic=monotonic() + 60)
    guard.check_active()
    stop.set()
    with pytest.raises(AttemptRefused) as cancelled:
        guard.check_active()
    assert cancelled.value.code == "preview_cancelled"
    expired = PreviewGuard(None, _claim(), stop=threading.Event(), deadline_monotonic=0.0)
    with pytest.raises(AttemptRefused) as overdue:
        expired.check_active()
    assert overdue.value.code == "preview_deadline_exceeded"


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
    assert PreviewChildFailure(code=code).outcome == "refused"


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("preview_deadline_exceeded", 504),
        ("preview_runtime_unavailable", 503),
        ("preview_busy", 503),
        ("preview_input_limit", 413),
        ("preview_payload_too_large", 413),
        ("preview_authority_revoked", 403),
        ("preview_plan_changed", 409),
        ("preview_catalogue_changed", 409),
        ("preview_internal_error", 500),
    ],
)
def test_every_refusal_is_uncacheable_and_carries_only_its_code(code, status):
    refusal = preview_refusal(code)
    assert refusal.status_code == status
    assert refusal.detail == {"code": code}
    assert refusal.headers == {"Cache-Control": "private, no-store"}


def _pipes():
    output_read, output_write = os.pipe()
    exit_read, exit_write = os.pipe()
    return output_read, output_write, exit_read, exit_write


def _read_report(monkeypatch, output_fd, exit_fd, *, timeout, limit, refused=None):
    supervisor = object.__new__(preview_supervisor.PreviewSupervisor)
    supervisor._engine = object()
    claim = None
    if refused is not None:
        monkeypatch.setattr(preview_supervisor, "Session", lambda *_: nullcontext(object()))
        monkeypatch.setattr(preview_supervisor, "bound_control_session", lambda *_: None)
        monkeypatch.setattr(preview_supervisor, "preview_refused", lambda *_: refused())
        claim = _claim()
    reader = child_process.FramedReader(
        output_fd, chunk_bytes=preview_supervisor.READ_CHUNK_BYTES
    )
    return supervisor._read_line(
        reader, SimpleNamespace(fd=exit_fd), timeout, limit, claim=claim
    )


def test_a_report_is_framed_on_its_newline_and_trailing_bytes_are_not_consumed(monkeypatch):
    output_read, output_write, exit_read, _exit_write = _pipes()
    os.write(output_write, b'{"outcome":"refused"}\nrest')
    line, refusal = _read_report(monkeypatch, output_read, exit_read, timeout=1.0, limit=1024)
    assert (line, refusal) == (b'{"outcome":"refused"}', None)


@pytest.mark.parametrize("size", [7, 8, 9])
@pytest.mark.parametrize("chunk_bytes", [3, 64 * 1024])
def test_a_terminated_report_obeys_the_payload_ceiling(monkeypatch, size, chunk_bytes):
    monkeypatch.setattr(preview_supervisor, "READ_CHUNK_BYTES", chunk_bytes)
    descriptors = _pipes()
    output_read, output_write, exit_read, _exit_write = descriptors
    try:
        payload = b"x" * size
        os.write(output_write, payload + b"\n")
        result = _read_report(monkeypatch, output_read, exit_read, timeout=1.0, limit=8)
        expected = (payload, None) if size <= 8 else (None, "preview_payload_too_large")
        assert result == expected
    finally:
        for descriptor in descriptors:
            os.close(descriptor)


def test_a_child_that_never_frames_its_report_is_refused_at_the_payload_ceiling(monkeypatch):
    output_read, output_write, exit_read, _exit_write = _pipes()
    os.set_blocking(output_write, False)
    written = 0
    while written < 300_000:
        try:
            written += os.write(output_write, b"x" * 65536)
        except BlockingIOError:
            break
    line, refusal = _read_report(monkeypatch, output_read, exit_read, timeout=2.0, limit=1024)
    assert line is None and refusal == "preview_payload_too_large"


def test_a_closed_pipe_and_a_readable_exit_both_end_the_read_without_a_report(monkeypatch):
    output_read, output_write, exit_read, _exit_write = _pipes()
    os.close(output_write)
    assert _read_report(
        monkeypatch, output_read, exit_read, timeout=1.0, limit=1024
    ) == (None, None)
    output_read, _output_write, exit_read, exit_write = _pipes()
    os.write(exit_write, b"\0")
    assert _read_report(
        monkeypatch, output_read, exit_read, timeout=1.0, limit=1024
    ) == (None, None)


def test_a_silent_child_is_refused_at_the_original_deadline(monkeypatch):
    output_read, _output_write, exit_read, _exit_write = _pipes()
    line, refusal = _read_report(monkeypatch, output_read, exit_read, timeout=0.05, limit=1024)
    assert line is None and refusal == "preview_deadline_exceeded"


def test_a_cancellation_seen_while_waiting_stops_the_read_before_the_deadline(monkeypatch):
    output_read, _output_write, exit_read, _exit_write = _pipes()
    started = monotonic()
    line, refusal = _read_report(
        monkeypatch, output_read, exit_read, timeout=30.0, limit=1024,
        refused=lambda: "preview_cancelled",
    )
    assert (line, refusal) == (None, "preview_cancelled")
    assert monotonic() - started < 5.0


def test_a_steadily_writing_child_is_still_cancelled_and_still_hits_its_deadline(monkeypatch):
    """A readable pipe must not defer cancellation until the payload ceiling is reached."""
    output_read, output_write, exit_read, _exit_write = _pipes()
    os.set_blocking(output_write, False)

    def keep_writing():
        while True:
            try:
                os.write(output_write, b"x" * 4096)
            except (BlockingIOError, OSError):
                return

    writer = threading.Thread(target=keep_writing, daemon=True)
    writer.start()
    polls = []
    line, refusal = _read_report(
        monkeypatch,
        output_read,
        exit_read,
        timeout=30.0,
        limit=PREVIEW_PAYLOAD_BYTES,
        refused=lambda: (polls.append(1), "preview_cancelled")[1],
    )
    assert (line, refusal) == (None, "preview_cancelled")
    assert polls
    output_read2, output_write2, exit_read2, _e2 = _pipes()
    os.set_blocking(output_write2, False)
    threading.Thread(target=keep_writing, daemon=True).start()
    started = monotonic()
    line, refusal = _read_report(
        monkeypatch, output_read2, exit_read2, timeout=0.2, limit=PREVIEW_PAYLOAD_BYTES
    )
    assert (line, refusal) == (None, "preview_deadline_exceeded")
    assert monotonic() - started < 5.0


def test_a_read_without_a_poll_callback_never_spins_on_a_zero_timeout(monkeypatch):
    """The handshake read has no poll, so its interval must still advance between waits."""

    waits = []
    real_select = child_process.select.select

    def record(readable, writable, exceptional, timeout):
        waits.append(timeout)
        if len(waits) > 6:
            return ([readable[1]], [], [])
        return real_select(readable, writable, exceptional, min(timeout, 0.05))

    monkeypatch.setattr(child_process.select, "select", record)
    monkeypatch.setattr(preview_supervisor, "REFUSAL_POLL_SECONDS", 0.01)
    output_read, _output_write, exit_read, _exit_write = _pipes()
    assert _read_report(
        monkeypatch, output_read, exit_read, timeout=30.0, limit=1024
    ) == (None, None)
    assert len(waits) > 3
    assert all(wait > 0 for wait in waits)


def test_the_child_timer_never_grants_time_past_the_deadline(monkeypatch):
    """signal.alarm rounds a sub-second remainder up to a whole second; setitimer does not."""

    armed = []
    monkeypatch.setattr(
        preview_child.signal, "setitimer", lambda which, seconds: armed.append(seconds)
    )
    monkeypatch.setattr(
        preview_child.signal,
        "alarm",
        lambda _seconds: pytest.fail("alarm cannot express a sub-second deadline"),
    )
    monkeypatch.setattr(preview_child.signal, "signal", lambda *_: None)
    monkeypatch.setattr(preview_child.resource, "setrlimit", lambda *_: None)
    monkeypatch.setattr(
        preview_child, "process_start_ticks", lambda _pid: 11
    )
    descriptor = PreviewDescriptor(
        claim=_claim(seconds=0.25, now=FROZEN_NOW),
        storage_root="/srv",
        address_space_bytes=1024**3,
    )
    monkeypatch.setattr(
        preview_child.sys, "stdin", _script(descriptor.model_dump_json() + "\n")
    )
    monkeypatch.setattr(preview_child.sys, "stdout", _sink())
    assert preview_child.main(
        run=lambda *_a, **_k: pytest.fail("GO was never sent"), now=lambda: FROZEN_NOW
    ) == 3
    assert armed == [0.25]


def _script(text_value: str) -> SimpleNamespace:
    data = iter(text_value)
    return SimpleNamespace(read=lambda _n: next(data, ""))


def _sink() -> SimpleNamespace:
    return SimpleNamespace(write=lambda _value: None, flush=lambda: None)


def test_the_child_frames_its_stdin_lines_and_refuses_an_oversized_descriptor():
    stream = SimpleNamespace(_data=iter("hello\nworld\n"))
    stream.read = lambda _n: next(stream._data, "")
    assert _read_bounded_line(stream, 32) == "hello"
    assert _read_bounded_line(stream, 32) == "world"
    assert _read_bounded_line(stream, 32) is None
    long = SimpleNamespace(_data=iter("x" * 100 + "\n"))
    long.read = lambda _n: next(long._data, "")
    assert _read_bounded_line(long, 8) is None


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
    with Session(previewable.engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
        assert preview.cancel_requested_at is not None
        assert preview.claimed_at is None and preview.payload is None
        assert preview.deadline_at - preview.created_at == timedelta(seconds=unanswered_budget)

    assert {model: _rows(previewable.engine, model) for model in DOMAIN_TABLES} == before
    assert _rows(previewable.engine, ScientificPreviewAttempt) == 1
    assert _rows(previewable.engine, ScientificPreparationAdmission) == 1


@pytest.mark.integration
def test_a_specification_the_trusted_plan_does_not_cover_is_refused_before_dispatch(
    previewable,
):
    unapproved = _spec(previewable.catalogue)
    unapproved["input"]["metric_id"] = str(uuid4())
    metric = _post(previewable, spec=unapproved)
    assert metric.status_code == 409
    assert metric.json()["detail"] == {"code": "metric_not_approved"}
    dimensionless = _spec(previewable.catalogue)
    dimensionless["output"] = {"unit_id": None, "dimensionless": True}
    conversion = _post(previewable, spec=dimensionless)
    assert conversion.status_code == 409
    assert conversion.json()["detail"] == {"code": "output_conversion_not_approved"}
    assert _rows(previewable.engine, ScientificPreviewAttempt) == 0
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
    assert _rows(previewable.engine, ScientificPreviewAttempt) == 0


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
    assert _rows(previewable.engine, ScientificPreviewAttempt) == 0


@pytest.mark.integration
def test_a_preview_the_route_cancelled_releases_nothing(previewable, unanswered_budget):

    engine = previewable.engine
    assert _post(previewable).status_code == 503
    with Session(engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
        released, withheld = release_preview_payload(
            db, previewable.actor, preview.id, preview.token
        )
        db.commit()
        assert (released, withheld) == (None, "preview_cancelled")
        assert db.get(ScientificPreviewAttempt, preview.id).payload is None


@pytest.mark.integration
def test_a_cancelled_preview_never_releases_private_output(previewable, unanswered_budget):

    engine = previewable.engine
    assert _post(previewable).status_code == 503
    with Session(engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
        cancel_preview(db, preview.id, preview.token)
        db.commit()
        assert release_preview_payload(db, previewable.actor, preview.id, preview.token) == (
            None,
            "preview_cancelled",
        )
        db.commit()
        assert db.get(ScientificPreviewAttempt, preview.id).payload is None


@pytest.mark.integration
def test_an_unclaimed_preview_never_locks_a_principal_out_of_preparations(previewable, unanswered_budget):
    """Two undispatched previews must not exhaust the concurrency limit for good."""

    engine = previewable.engine
    for _ in range(PREPARATION_CONCURRENT_LIMITS["principal"]):
        assert _post(previewable).status_code == 503
    with Session(engine) as db:
        assert db.scalar(select(func.count(ScientificPreviewAttempt.id))) == 2
        assert db.scalar(
            select(func.count(ScientificPreviewAttempt.id)).where(
                ScientificPreviewAttempt.released_at.is_(None)
            )
        ) == 2
        _age_admissions(db)
        assert (
            admit_preparation(
                db,
                workspace_id=previewable.actor.active_workspace.id,
                principal_id=previewable.actor.id,
                ttl_seconds=FAMILY_POLICIES["preview"].wall_deadline_seconds,
            )
            is not None
        )
        db.rollback()


@pytest.mark.integration
def test_occupancy_is_a_database_predicate_that_outlives_the_logical_deadline(previewable):
    """Recorded process identity, not liveness, is what an admission counts."""

    engine = previewable.engine
    _admit(previewable, PREPARATION_CONCURRENT_LIMITS["principal"])
    with Session(engine) as db:
        _claim_with_child(db)
        _age_admissions(db)
        with pytest.raises(AdmissionRefused, match="preparation_concurrency_exceeded"):
            admit_preparation(
                db,
                workspace_id=previewable.actor.active_workspace.id,
                principal_id=previewable.actor.id,
                ttl_seconds=FAMILY_POLICIES["preview"].wall_deadline_seconds,
            )
        db.rollback()


def _finalize_every_preview(db, *, backend_confirmed: bool) -> None:
    for preview in db.scalars(select(ScientificPreviewAttempt)).all():
        finalize_preview(
            db,
            preview_id=preview.id,
            token=preview.token,
            code="prepared",
            payload=None,
            exit_confirmed=True,
            backend_confirmed=backend_confirmed,
        )
    db.commit()


@pytest.mark.integration
def test_a_contained_preview_gives_its_preparation_slot_back_before_the_ttl(previewable):
    """Completed previews used to hold the principal's allowance until their TTL expired."""

    engine = previewable.engine
    _admit(previewable, PREPARATION_CONCURRENT_LIMITS["principal"])
    with Session(engine) as db:
        _claim_with_child(db)
        db.commit()
        _finalize_every_preview(db, backend_confirmed=True)
        admissions = db.scalars(select(ScientificPreparationAdmission)).all()
        assert len(admissions) == 2
        assert all(admission.finished_at is not None for admission in admissions)
        assert all(admission.expires_at > utc_now() for admission in admissions)
    _admit(previewable)
    assert _rows(engine, ScientificPreviewAttempt) == 3


@pytest.mark.integration
def test_a_preview_without_proven_containment_keeps_its_preparation_slot(previewable):
    engine = previewable.engine
    _admit(previewable, PREPARATION_CONCURRENT_LIMITS["principal"])
    with Session(engine) as db:
        _claim_with_child(db)
        db.commit()
        _finalize_every_preview(db, backend_confirmed=False)
        assert db.scalars(select(ScientificPreparationAdmission.finished_at)).all() == [None, None]
        assert db.scalars(select(ScientificPreviewAttempt.released_at)).all() == [None, None]
        with pytest.raises(AdmissionRefused, match="preparation_concurrency_exceeded"):
            admit_preparation(
                db,
                workspace_id=previewable.actor.active_workspace.id,
                principal_id=previewable.actor.id,
                ttl_seconds=FAMILY_POLICIES["preview"].wall_deadline_seconds,
            )
        db.rollback()


@pytest.mark.integration
def test_a_preview_runs_once_inside_ten_seconds(previewable):
    _admit(previewable)
    host = HostIdentity(uuid4(), 4026531836, uuid4())
    with Session(previewable.engine) as db:
        claim = claim_next_preview(db, host=host, supervisor_pid=os.getpid(), supervisor_start_ticks=0)
        preview = db.get_one(ScientificPreviewAttempt, claim.preview_id)
        assert preview.deadline_at - preview.created_at == timedelta(seconds=10)
        assert finalize_preview(
            db,
            preview_id=claim.preview_id,
            token=claim.token,
            code="preview_runtime_unavailable",
            payload=None,
            exit_confirmed=True,
            backend_confirmed=True,
        ) == "preview_runtime_unavailable"
        db.commit()
        assert claim_next_preview(
            db, host=host, supervisor_pid=os.getpid(), supervisor_start_ticks=0
        ) is None


def test_expiry_deletes_an_unclaimed_preview_and_keeps_one_with_a_live_child(previewable):

    engine = previewable.engine
    _admit(previewable, 2)
    with Session(engine) as db:
        _claim_with_child(db, limit=1)
        _age_admissions(db)
        assert expire_preparations(db) == 1
        db.commit()
        assert db.scalar(select(func.count(ScientificPreviewAttempt.id))) == 1
        assert db.scalar(select(func.count(ScientificPreparationAdmission.id))) == 1
        held = db.scalars(select(ScientificPreviewAttempt)).one()
        assert held.child_pid is not None and held.released_at is None


@pytest.mark.integration
def test_the_database_refuses_to_rewrite_a_preview_identity(previewable, unanswered_budget):
    engine = previewable.engine
    assert _post(previewable).status_code == 503
    with Session(engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
    for column, value in (
        ("token", str(uuid4())),
        ("deadline_at", "now() + interval '1 hour'"),
        ("request_digest", f"'{'a' * 64}'"),
        ("principal_id", f"'{uuid4()}'"),
    ):
        with Session(engine) as db:
            literal = value if value.startswith(("now(", "'")) else f"'{value}'"
            with pytest.raises(IntegrityError, match="identity is immutable"):
                db.execute(
                    text(
                        f"UPDATE scientific_preview_attempts SET {column} = {literal}"
                        " WHERE id = :id"
                    ),
                    {"id": preview.id},
                )
            db.rollback()


@pytest.mark.integration
def test_the_database_refuses_to_rewrite_a_recorded_child_identity(previewable):
    engine = previewable.engine
    _admit(previewable)
    with Session(engine) as db:
        _claim_with_child(db)
        db.commit()
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
        with pytest.raises(IntegrityError, match="identity is immutable"):
            db.execute(
                text("UPDATE scientific_preview_attempts SET child_pid = 999 WHERE id = :id"),
                {"id": preview.id},
            )
        db.rollback()


@pytest.mark.integration
def test_a_prepared_preview_is_withheld_until_containment_is_proven(previewable):

    engine = previewable.engine
    _admit(previewable)
    with Session(engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
        db.execute(
            text(
                "UPDATE scientific_preview_attempts SET"
                " finished_at = now(), terminal_reason = 'prepared',"
                " payload = cast(:payload AS jsonb), payload_bytes = :size WHERE id = :id"
            ),
            {"payload": '{"kind": "response_preview"}', "size": 30, "id": preview.id},
        )
        db.commit()
        withheld = release_preview_payload(db, previewable.actor, preview.id, preview.token)
        db.commit()
        assert withheld == (None, "preview_containment_unproven")
        assert db.get(ScientificPreviewAttempt, preview.id).payload is None


@pytest.mark.integration
def test_a_cancelled_preview_is_never_sent_go(previewable):

    engine = previewable.engine
    _admit(previewable)
    with Session(engine) as db:
        row = db.scalars(select(ScientificPreviewAttempt)).one()
        cancel_preview(db, row.id, row.token)
        db.commit()
        claim = PreviewClaim(
            preview_id=row.id,
            admission_id=row.admission_id,
            token=row.token,
            workspace_id=row.workspace_id,
            experiment_id=row.experiment_id,
            run_id=row.run_id,
            deadline_at=row.deadline_at,
        )
        assert record_preview_child(db, claim, child_pid=4242, child_start_ticks=7) is False
        assert db.get(ScientificPreviewAttempt, row.id).child_pid is None


@pytest.mark.integration
def test_the_watchdog_ends_a_preview_whose_supervisor_is_gone(previewable):
    """Without this pass a claimed preview whose supervisor died stays occupied for ever."""

    engine = previewable.engine
    boot, inode = uuid4(), 4026531836
    _admit(previewable)
    with Session(engine) as db:
        _claim_with_backend(db, boot=boot, inode=inode)
        db.commit()
    host = HostIdentity(boot, inode, uuid4())
    with Session(engine) as db:
        stranded = db.scalars(select(ScientificPreviewAttempt)).one()
        assert stranded.released_at is None and stranded.finished_at is None
    assert ResponseWatchdog(
        engine, host=host, now=clock_after(FAMILY_POLICIES["preview"].wall_deadline_seconds + 1)
    ).run_once() == 1
    with Session(engine) as db:
        recovered = db.scalars(select(ScientificPreviewAttempt)).one()
        assert recovered.terminal_reason == "preview_deadline_exceeded"
        assert recovered.exit_confirmed_at is not None
        assert recovered.released_at is not None and recovered.backend_pid is None


@pytest.mark.integration
@pytest.mark.containment
def test_the_watchdog_leaves_a_preview_its_own_supervisor_still_owns(previewable):
    """Liveness comes from /proc, so only a real Linux host can prove the owner is alive."""

    engine = previewable.engine
    boot, inode = uuid4(), 4026531836
    _admit(previewable)
    with Session(engine) as db:
        _claim_with_backend(db, boot=boot, inode=inode, supervisor_pid=os.getpid())
        db.commit()
    host = HostIdentity(boot, inode, uuid4())
    assert ResponseWatchdog(
        engine, host=host, now=clock_after(FAMILY_POLICIES["preview"].wall_deadline_seconds + 1)
    ).run_once() == 0
    with Session(engine) as db:
        held = db.scalars(select(ScientificPreviewAttempt)).one()
        assert held.released_at is None and held.finished_at is None


@pytest.mark.integration
def test_a_watchdog_pass_expires_stale_admissions_and_keeps_occupied_ones(previewable):
    """Nothing else sweeps admissions, so without this pass they accumulate for ever."""

    engine = previewable.engine
    _admit(previewable, 2)
    with Session(engine) as db:
        _claim_with_backend(db, limit=1)
        _age_admissions(db)
        db.commit()
    assert _rows(engine, ScientificPreviewAttempt) == 2
    assert _rows(engine, ScientificPreparationAdmission) == 2
    ResponseWatchdog(engine, host=HostIdentity(uuid4(), 4026531836, uuid4())).run_once()
    assert _rows(engine, ScientificPreviewAttempt) == 1
    assert _rows(engine, ScientificPreparationAdmission) == 1
    with Session(engine) as db:
        held = db.scalars(select(ScientificPreviewAttempt)).one()
        assert held.backend_pid is not None and held.released_at is None


def _consume(fixture, storage_root):
    """Claim, evaluate and finalise one preview exactly as the real consumer does."""

    url = str(fixture.engine.url.render_as_string(hide_password=False))
    with Session(fixture.engine) as db:
        claim = claim_next_preview(
            db,
            host=HostIdentity(uuid4(), 4026531836, uuid4()),
            supervisor_pid=os.getpid(),
            supervisor_start_ticks=0,
        )
    assert claim is not None
    report = run_preview(
        claim,
        database_url=url,
        storage_root=storage_root,
        stop=threading.Event(),
    )
    prepared = report.outcome == "prepared"
    with Session(fixture.engine) as db:
        finalize_preview(
            db,
            preview_id=claim.preview_id,
            token=claim.token,
            code="prepared" if prepared else report.code,
            payload=report.preview if prepared else None,
            exit_confirmed=True,
            backend_confirmed=True,
        )
        db.commit()
    return claim, report


def _be_the_consumer(fixture, storage_root):
    claim, report = _consume(fixture, storage_root)
    assert report.outcome == "prepared", report
    with Session(fixture.engine) as db:
        settled = db.get(ScientificPreviewAttempt, claim.preview_id)
        assert settled.released_at is not None, "occupancy is freed on containment proof"
        assert settled.payload is not None, "the payload is waiting for its caller"
    return report.preview


@pytest.mark.integration
def test_a_successful_preview_reaches_its_caller_exactly_once(
    previewable,
    monkeypatch,
    tmp_path,
):
    """The whole delivery, on a row already released by containment proof.

    Every successful preview returned 500 because the release guard refused the update
    that hands the payload over. Nothing asserted a 200 through the route, so nothing
    caught it.
    """

    engine = previewable.engine
    consumed = []

    def poll(db, preview_id, token):
        if not consumed:
            consumed.append(_be_the_consumer(previewable, tmp_path))
        return service.preview_terminal_reason(db, preview_id, token)

    monkeypatch.setattr("app.api.endpoints.response_preview.preview_terminal_reason", poll)
    response = _post(previewable)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["committed"] is False and body["kind"] == "response_preview"
    assert body["snapshot"] == consumed[0].snapshot.model_dump(mode="json")
    assert response.headers["Cache-Control"] == "private, no-store"
    with Session(engine) as db:
        taken = db.scalars(select(ScientificPreviewAttempt)).one()
        assert taken.payload is None and taken.payload_bytes is None
        assert taken.released_at is not None
        again = service.release_preview_payload(db, previewable.actor, taken.id, taken.token)
        assert again == (None, "preview_internal_error")


@pytest.mark.parametrize(
    ("remaining", "expected"), [(60.0, 1005.0), (1.5, 1001.5), (0.0, 1000.0)]
)
def test_the_handshake_wait_is_taken_from_the_original_deadline(
    monkeypatch, remaining, expected
):
    """A cold start may spend the caller's budget; it may never extend it."""

    deadlines = []

    def record(_reader, *, deadline, **kwargs):
        deadlines.append(deadline)
        return None, "frame_deadline_exceeded"

    monkeypatch.setattr(child_process.FramedReader, "read", record)
    monkeypatch.setattr(preview_supervisor, "monotonic", lambda: 1000.0)
    supervisor = object.__new__(preview_supervisor.PreviewSupervisor)
    supervisor._now = lambda: FROZEN_NOW
    supervisor._handshake_seconds = 5.0
    supervisor._storage_root = "/srv"
    supervisor._address_space_bytes = 1024**3
    written = []
    process = SimpleNamespace(
        stdout=SimpleNamespace(fileno=lambda: 0),
        stdin=SimpleNamespace(write=written.append, flush=lambda: None),
    )
    report, refusal = supervisor._gate_and_monitor(
        process,
        SimpleNamespace(fd=1, pid=1, start_ticks=1),
        _claim(seconds=remaining, now=FROZEN_NOW),
    )
    assert (report, refusal) == (None, "preview_deadline_exceeded")
    assert deadlines == [expected]
    assert written, "the descriptor is sent before the child is waited on"


@pytest.mark.parametrize(
    ("remaining", "expected"),
    [(0.0, "preview_deadline_exceeded"), (60.0, "preview_internal_error")],
)
def test_a_child_that_exits_without_a_report_is_classified_by_the_original_deadline(
    monkeypatch, remaining, expected
):
    """The child's wall timer can end it before the supervisor's own read reaches the deadline."""

    monkeypatch.setattr(child_process.FramedReader, "read", lambda *_a, **_k: (None, None))
    supervisor = object.__new__(preview_supervisor.PreviewSupervisor)
    supervisor._now = lambda: FROZEN_NOW
    outcome = supervisor._monitor(
        child_process.FramedReader(0),
        SimpleNamespace(fd=1),
        _claim(seconds=remaining, now=FROZEN_NOW),
    )
    assert outcome == (None, expected)


def _consume_on_first_poll(monkeypatch, fixture, storage_root) -> None:
    consumed = []

    def poll(db, preview_id, token):
        if not consumed:
            consumed.append(_consume(fixture, storage_root))
        return service.preview_terminal_reason(db, preview_id, token)

    monkeypatch.setattr("app.api.endpoints.response_preview.preview_terminal_reason", poll)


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
    with Session(engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
        assert preview.payload is None and preview.released_at is not None
        assert db.scalars(select(ScientificPreparationAdmission.finished_at)).one() is not None


@pytest.mark.integration
def test_an_unmapped_storage_refusal_is_an_internal_error_with_its_code_logged(
    previewable, monkeypatch, tmp_path, caplog
):
    def refuse(*_args, **_kwargs):
        raise RetainedStorageError("retained_accounting_mismatch")

    monkeypatch.setattr(preview_child, "prepare_scalar_preview", refuse)
    _consume_on_first_poll(monkeypatch, previewable, tmp_path)
    with caplog.at_level("WARNING", logger=preview_child.__name__):
        response = _post(previewable)
    assert response.status_code == 500, response.text
    assert response.json()["detail"] == {"code": "preview_internal_error"}
    child_records = [r for r in caplog.records if r.name == preview_child.__name__]
    assert [record.getMessage() for record in child_records] == [
        f"Preview {_only_preview_id(previewable)} refused by retained storage:"
        " retained_accounting_mismatch"
    ]


def _only_preview_id(fixture):
    with Session(fixture.engine) as db:
        return db.scalars(select(ScientificPreviewAttempt.id)).one()
