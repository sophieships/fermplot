"""Which response job failures the system may retry without a person."""

import pytest

from app.core.response_job_status import system_retryable_response_failure


@pytest.mark.parametrize(
    ("code", "storage_refusal"),
    [
        ("authority_revoked", None),
        ("busy_contention", None),
        ("capability_disabled", None),
        ("implementation_changed", None),
        ("lease_expired", None),
        ("lease_lost", None),
        ("worker_stopped", None),
        ("storage_refused", "retained_file_changed"),
        ("storage_refused", "retained_reservation_inactive"),
        ("storage_refused", "retained_storage_busy"),
    ],
)
def test_the_system_retries_a_failure_the_inputs_did_not_cause(code, storage_refusal):
    assert system_retryable_response_failure(code, storage_refusal)


@pytest.mark.parametrize(
    ("code", "storage_refusal"),
    [
        (None, None),
        ("deadline_exceeded", None),
        ("internal_error", None),
        ("spec_version_stale", None),
        ("sql_deadline_exceeded", None),
        ("storage_refused", None),
        ("storage_refused", "retained_record_limit"),
        ("storage_refused", "retained_reservation_exhausted"),
        ("internal_error", "retained_storage_busy"),
    ],
)
def test_the_system_leaves_a_failure_the_same_inputs_would_repeat(code, storage_refusal):
    assert not system_retryable_response_failure(code, storage_refusal)
