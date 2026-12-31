"""Closed response preview request and payload contracts."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.response_preview import ResponsePreview, ResponsePreviewRequest
from app.services.response_preview import storage_refusal_code
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_methods import Outcome

SPEC = {
    "input": {"metric_id": str(uuid4()), "source_kind": "measurements"},
    "calculation": {"method": "max:v1"},
    "output": {"unit_id": str(uuid4())},
}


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
                    "quality_excluded": 0,
                    "missing_value": 0,
                    "untimed": 0,
                    "outside_window": 0,
                    "non_finite": 0,
                    "included": 1,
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
        ResponsePreviewRequest.model_validate(
            {"run_id": uuid4(), "spec": SPEC, "receipt_id": str(uuid4())}
        )
    with pytest.raises(ValidationError):
        ResponsePreviewRequest.model_validate(
            {"run_id": uuid4(), "spec": SPEC, "workspace_id": str(uuid4())}
        )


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
