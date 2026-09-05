"""What one attempt's failure envelope carries, and what it refuses to carry."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.models.domain import IngestionJob
from app.services.audit_snapshots import UNCLASSIFIED_FAILURE_CODE
from app.services.ingestion_pipeline import AssayRowResolutionError
from app.workers.failure_envelope import FailureEnvelope, capture_failure_envelope


def _job(**kwargs) -> IngestionJob:
    return IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", **kwargs)


def test_the_failing_step_envelope_survives_its_exception():
    job = _job(
        current_step="intake",
        error_detail={
            "step": "intake",
            "message": "Source file not found",
            "code": "source_file_missing",
            "file_path": "/srv/uploads/gone.csv",
        },
    )

    envelope = capture_failure_envelope(
        job,
        FileNotFoundError("/srv/uploads/gone.csv"),
        attempt=2,
    )

    assert envelope.code == "source_file_missing"
    assert envelope.step == "intake"
    assert envelope.message == "Source file not found"
    assert envelope.context == {}
    assert envelope.attempt == 2
    assert envelope.error_type == "FileNotFoundError"
    assert envelope.internal_message == "/srv/uploads/gone.csv"


@pytest.mark.parametrize("private_key", ["file_path", "checksum"])
def test_server_side_names_never_reach_the_envelope(private_key: str):
    job = _job(
        error_detail={
            "step": "assay_ingest",
            "code": "assay_source_checksum_mismatch",
            private_key: "/srv/uploads/kept.csv",
            "actual_checksum": "abc123",
        }
    )

    envelope = capture_failure_envelope(job, ValueError("boom"), attempt=1)

    assert private_key not in envelope.context
    assert envelope.context == {"actual_checksum": "abc123"}
    assert private_key not in envelope.as_error_detail()


def test_a_coded_exception_names_a_failure_the_pipeline_did_not_record():
    job = _job(current_step="assay_ingest")

    envelope = capture_failure_envelope(
        job,
        AssayRowResolutionError(
            "Row 3: unknown unit symbol 'furlongs'",
            code="unknown_unit",
            context={"row": 3, "unit": "furlongs", "file_path": "/srv/kept.csv"},
        ),
        attempt=1,
    )

    assert envelope.code == "unknown_unit"
    assert envelope.step == "assay_ingest"
    assert envelope.context == {"row": 3, "unit": "furlongs"}
    assert envelope.policy.automatic_retry is False
    assert envelope.policy.operator_retry is True


def test_an_unnamed_failure_takes_the_unclassified_code(caplog):
    job = _job(current_step="curate")

    with caplog.at_level("WARNING"):
        envelope = capture_failure_envelope(job, KeyError("variables"), attempt=3)

    assert envelope.code == UNCLASSIFIED_FAILURE_CODE
    assert envelope.step == "curate"
    assert envelope.policy.automatic_retry is True
    assert "no classified code" in caplog.text


def test_the_worker_failure_snapshot_carries_the_resolved_code():
    job = _job(
        current_step="parse",
        error_detail={"step": "parse", "code": "csv_parse_invalid", "message": "bad"},
    )

    detail = capture_failure_envelope(job, ValueError("bad"), attempt=1).as_error_detail()

    assert detail["code"] == "csv_parse_invalid"
    assert detail["worker_failure"]["code"] == "csv_parse_invalid"
    assert detail["worker_failure"]["error_type"] == "ValueError"
    assert detail["worker_failure"]["job_id"] == str(job.id)
    assert detail["worker_failure"]["attempt"] == 1


def test_an_envelope_cannot_be_built_without_a_code_or_with_a_server_path():
    with pytest.raises(ValueError, match="stable code"):
        FailureEnvelope(
            code="",
            message="m",
            step=None,
            context={},
            job_id="j",
            data_source_id="d",
            attempt=1,
            error_type="ValueError",
            internal_message="m",
        )
    with pytest.raises(ValueError, match="file_path"):
        FailureEnvelope(
            code="source_file_missing",
            message="m",
            step=None,
            context={"file_path": "/srv/kept.csv"},
            job_id="j",
            data_source_id="d",
            attempt=1,
            error_type="ValueError",
            internal_message="m",
        )


def test_a_context_cannot_overwrite_the_envelopes_own_keys():
    with pytest.raises(ValueError, match="code"):
        FailureEnvelope(
            code="source_file_missing",
            message="m",
            step="intake",
            context={"code": "assay_source_read_failed"},
            job_id="j",
            data_source_id="d",
            attempt=1,
            error_type="ValueError",
            internal_message="m",
        )


def test_a_coded_exceptions_context_cannot_replace_the_code_it_named():
    job = _job(current_step="assay_ingest")

    envelope = capture_failure_envelope(
        job,
        AssayRowResolutionError(
            "Row 3: unknown unit symbol 'furlongs'",
            code="unknown_unit",
            context={"code": "assay_source_read_failed", "step": "parse", "row": 3},
        ),
        attempt=1,
    )

    assert envelope.code == "unknown_unit"
    assert envelope.step == "assay_ingest"
    assert envelope.context == {"row": 3}
    assert envelope.as_error_detail()["code"] == "unknown_unit"


def test_the_captured_context_is_not_the_callers_mutable_mapping():
    context = {"row": 3}

    envelope = FailureEnvelope(
        code="unknown_unit",
        message="m",
        step="assay_ingest",
        context=context,
        job_id="j",
        data_source_id="d",
        attempt=1,
        error_type="ValueError",
        internal_message="m",
    )
    context["code"] = "assay_source_read_failed"

    assert envelope.as_error_detail()["code"] == "unknown_unit"
    assert dict(envelope.context) == {"row": 3}
