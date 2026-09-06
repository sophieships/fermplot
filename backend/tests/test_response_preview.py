"""Contained preview contracts: bounds, closed DTOs, framing, admission and zero writes."""

import os
import threading
from datetime import datetime, timedelta, timezone
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    ResponseJob,
    ScientificBlob,
    ScientificInputManifest,
    ScientificPreparationAdmission,
    ScientificPreviewAttempt,
    ScientificStorageReservation,
)
from app.schemas.response_preview import (
    PREVIEW_PAYLOAD_BYTES,
    PREVIEW_REQUEST_BYTES,
    PREVIEW_TOTAL_SECONDS,
    PreviewChildFailure,
    PreviewClaim,
    PreviewDescriptor,
    ResponsePreview,
    ResponsePreviewRequest,
)
from app.services.response_preview import preview_refusal
from app.services.retained_execution import (
    PREVIEW_LOCK_MS,
    PREVIEW_ROW_LIMIT,
    PREVIEW_STATEMENT_MS,
    RETAINED_BUDGET,
    SnapshotBudget,
)
from app.services.retained_storage import RetainedStorageError
from app.workers.preview_child import _read_bounded_line
from app.workers.preview_control import PreviewGuard, storage_refusal_code
from app.workers.preview_supervisor import read_framed_report
from app.workers.response_control import AttemptRefused
from tests.test_response_jobs_api import (  # noqa: F401
    _activate_plan,
    _experiment_with_runs,
    _spec,
    responses,
)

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


def _claim(seconds: float = 10) -> PreviewClaim:
    return PreviewClaim(
        preview_id=uuid4(),
        admission_id=uuid4(),
        token=uuid4(),
        workspace_id=uuid4(),
        experiment_id=uuid4(),
        run_id=uuid4(),
        deadline_at=datetime.now(timezone.utc) + timedelta(seconds=seconds),
    )


def test_interactive_budget_is_the_documented_row_and_differs_from_the_background_one():
    assert (PREVIEW_STATEMENT_MS, PREVIEW_LOCK_MS, PREVIEW_ROW_LIMIT) == (5_000, 250, 1_000_000)
    assert PREVIEW_TOTAL_SECONDS == 10
    assert PREVIEW_REQUEST_BYTES == 65_536
    assert PREVIEW_PAYLOAD_BYTES == 5 * 1024**2
    assert RETAINED_BUDGET == SnapshotBudget(
        wall_seconds=600,
        statement_ms=300_000,
        lock_ms=250,
        row_limit=25_000_000,
        count_before_extraction=False,
    )


def test_only_the_interactive_budget_counts_eligible_rows_before_extraction():
    assert RETAINED_BUDGET.count_before_extraction is False
    interactive = SnapshotBudget(
        wall_seconds=PREVIEW_TOTAL_SECONDS,
        statement_ms=PREVIEW_STATEMENT_MS,
        lock_ms=PREVIEW_LOCK_MS,
        row_limit=PREVIEW_ROW_LIMIT,
        count_before_extraction=True,
    )
    assert interactive.row_limit * 25 == RETAINED_BUDGET.row_limit


def test_a_preview_can_never_report_itself_as_committed_or_carry_extra_identities():
    with pytest.raises(ValidationError):
        ResponsePreview.model_validate({"committed": True})
    with pytest.raises(ValidationError, match="analysis_run_id"):
        ResponsePreview.model_validate({"analysis_run_id": str(uuid4())})
    assert ResponsePreview.model_fields["committed"].annotation.__args__ == (False,)
    assert not {"analysis_run_id", "analysis_result_id", "input_manifest_id", "job_id"} & set(
        ResponsePreview.model_fields
    )


def test_the_request_names_exactly_one_run_and_one_closed_spec():
    request = ResponsePreviewRequest(run_id=uuid4(), spec=SPEC)
    assert request.spec.selection.quality == ("good",)
    with pytest.raises(ValidationError):
        ResponsePreviewRequest(run_id=uuid4(), spec=SPEC, receipt_id=str(uuid4()))
    with pytest.raises(ValidationError):
        ResponsePreviewRequest(run_id=uuid4(), spec=SPEC, workspace_id=str(uuid4()))
    assert "run_ids" not in ResponsePreviewRequest.model_fields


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


def test_a_report_is_framed_on_its_newline_and_trailing_bytes_are_not_consumed():
    output_read, output_write, exit_read, _exit_write = _pipes()
    os.write(output_write, b'{"outcome":"refused"}\nrest')
    line, refusal = read_framed_report(output_read, exit_read, timeout=1.0, limit=1024)
    assert (line, refusal) == (b'{"outcome":"refused"}', None)


def test_a_child_that_never_frames_its_report_is_refused_at_the_payload_ceiling():
    output_read, output_write, exit_read, _exit_write = _pipes()
    os.set_blocking(output_write, False)
    written = 0
    while written < 300_000:
        try:
            written += os.write(output_write, b"x" * 65536)
        except BlockingIOError:
            break
    line, refusal = read_framed_report(output_read, exit_read, timeout=2.0, limit=1024)
    assert line is None and refusal == "preview_payload_too_large"


def test_a_closed_pipe_and_a_readable_exit_both_end_the_read_without_a_report():
    output_read, output_write, exit_read, _exit_write = _pipes()
    os.close(output_write)
    assert read_framed_report(output_read, exit_read, timeout=1.0, limit=1024) == (None, None)
    output_read, _output_write, exit_read, exit_write = _pipes()
    os.write(exit_write, b"\0")
    assert read_framed_report(output_read, exit_read, timeout=1.0, limit=1024) == (None, None)


def test_a_silent_child_is_refused_at_the_original_deadline():
    output_read, _output_write, exit_read, _exit_write = _pipes()
    line, refusal = read_framed_report(output_read, exit_read, timeout=0.05, limit=1024)
    assert line is None and refusal == "preview_deadline_exceeded"


def test_a_cancellation_seen_while_waiting_stops_the_read_before_the_deadline():
    output_read, _output_write, exit_read, _exit_write = _pipes()
    started = monotonic()
    line, refusal = read_framed_report(
        output_read, exit_read, timeout=30.0, limit=1024, poll=lambda: "preview_cancelled"
    )
    assert (line, refusal) == (None, "preview_cancelled")
    assert monotonic() - started < 5.0


def test_the_child_frames_its_stdin_lines_and_refuses_an_oversized_descriptor():
    stream = SimpleNamespace(_data=iter("hello\nworld\n"))
    stream.read = lambda _n: next(stream._data, "")
    assert _read_bounded_line(stream, 32) == "hello"
    assert _read_bounded_line(stream, 32) == "world"
    assert _read_bounded_line(stream, 32) is None
    long = SimpleNamespace(_data=iter("x" * 100 + "\n"))
    long.read = lambda _n: next(long._data, "")
    assert _read_bounded_line(long, 8) is None

@pytest.fixture
def previewable(responses):  # noqa: F811
    client, engine, actor, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=1)
    _activate_plan(engine, catalogue)
    return SimpleNamespace(
        client=client,
        engine=engine,
        actor=actor,
        catalogue=catalogue,
        experiment_id=experiment_id,
        run_id=run_ids[0],
    )


def _post(fixture, run_id=None, spec=None, experiment_id=None):
    return fixture.client.post(
        f"/api/experiments/{experiment_id or fixture.experiment_id}/responses/preview",
        json={
            "run_id": str(run_id or fixture.run_id),
            "spec": spec or _spec(fixture.catalogue),
        },
    )


def _rows(engine, model):
    with Session(engine) as db:
        return db.scalar(select(func.count(model.id)))


@pytest.mark.integration
def test_no_consumer_inside_the_original_deadline_is_a_bounded_structured_refusal(previewable):
    started = monotonic()
    response = _post(previewable)
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == {"code": "preview_runtime_unavailable"}
    assert response.headers["Cache-Control"] == "private, no-store"
    elapsed = monotonic() - started
    assert PREVIEW_TOTAL_SECONDS <= elapsed < PREVIEW_TOTAL_SECONDS + 5
    with Session(previewable.engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
        assert preview.cancel_requested_at is not None
        assert preview.claimed_at is None and preview.payload is None
        assert preview.deadline_at - preview.created_at == timedelta(seconds=PREVIEW_TOTAL_SECONDS)


@pytest.mark.integration
def test_a_preview_request_writes_only_its_admission_and_control_rows(previewable):
    before = {model: _rows(previewable.engine, model) for model in DOMAIN_TABLES}
    assert _post(previewable).status_code == 503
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
def test_a_held_preview_keeps_its_admission_slot_after_the_logical_expiry(previewable):
    """A child still running past ten seconds must not let another preview be admitted."""
    from app.services.scientific_admission import (
        PREPARATION_CONCURRENT_LIMITS,
        AdmissionRefused,
        admit_preparation,
    )

    engine = previewable.engine
    for _ in range(PREPARATION_CONCURRENT_LIMITS["principal"]):
        assert _post(previewable).status_code == 503
    with Session(engine) as db:
        db.execute(
            text(
                "UPDATE scientific_preparation_admissions SET"
                " admitted_at = now() - interval '10 min',"
                " expires_at = now() - interval '5 min'"
            )
        )
        db.execute(text("UPDATE scientific_preview_attempts SET cancel_requested_at = NULL"))
        db.commit()
        with pytest.raises(AdmissionRefused, match="preparation_concurrency_exceeded"):
            admit_preparation(
                db,
                workspace_id=previewable.actor.active_workspace.id,
                principal_id=previewable.actor.id,
                ttl_seconds=PREVIEW_TOTAL_SECONDS,
            )
        db.rollback()
        db.execute(
            text(
                "UPDATE scientific_preview_attempts SET finished_at = now(),"
                " terminal_reason = 'preview_cancelled', exit_confirmed_at = now(),"
                " released_at = now()"
            )
        )
        db.commit()
        assert admit_preparation(
            db,
            workspace_id=previewable.actor.active_workspace.id,
            principal_id=previewable.actor.id,
            ttl_seconds=PREVIEW_TOTAL_SECONDS,
        ) is not None
        db.rollback()


@pytest.mark.integration
def test_expiry_cleanup_keeps_an_unconfirmed_preview_and_frees_a_released_one(previewable):
    from app.services.scientific_admission import expire_preparations

    engine = previewable.engine
    assert _post(previewable).status_code == 503
    with Session(engine) as db:
        db.execute(
            text(
                "UPDATE scientific_preparation_admissions SET"
                " admitted_at = now() - interval '10 min',"
                " expires_at = now() - interval '5 min'"
            )
        )
        db.commit()
        assert expire_preparations(db) == 0
        db.commit()
        assert _rows(engine, ScientificPreviewAttempt) == 1
        db.execute(
            text(
                "UPDATE scientific_preview_attempts SET finished_at = now(),"
                " terminal_reason = 'preview_cancelled', exit_confirmed_at = now(),"
                " released_at = now()"
            )
        )
        db.commit()
        assert expire_preparations(db) == 1
        db.commit()
    assert _rows(engine, ScientificPreparationAdmission) == 0
    assert _rows(engine, ScientificPreviewAttempt) == 0


@pytest.mark.integration
def test_an_unfinished_preview_releases_nothing_and_keeps_its_payload_slot_empty(
    previewable,
):
    from app.services.response_preview import release_preview_payload

    engine = previewable.engine
    assert _post(previewable).status_code == 503
    with Session(engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
        preview.cancel_requested_at = None
        db.commit()
        released, withheld = release_preview_payload(
            db, previewable.actor, preview.id, preview.token
        )
        db.commit()
        assert (released, withheld) == (None, "preview_internal_error")
        assert db.get(ScientificPreviewAttempt, preview.id).payload is None


@pytest.mark.integration
def test_a_cancelled_preview_never_releases_private_output(previewable):
    from app.services.response_preview import cancel_preview, release_preview_payload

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
