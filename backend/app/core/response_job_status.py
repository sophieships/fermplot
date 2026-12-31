"""The response and preview job kinds, a response job's public states and its failure codes."""

from enum import StrEnum

RESPONSE_JOB_KIND = "response"
QUANTITY_JOB_KIND = "run_quantity"
RETAINED_JOB_KINDS = (RESPONSE_JOB_KIND, QUANTITY_JOB_KIND)
PREVIEW_JOB_KIND = "preview"


class ResponseJobState(StrEnum):
    """Public lifecycle of one explicit scalar computation request; its job's state."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ResponseFailureCode(StrEnum):
    """Why a response job failed; also every reason a claim of it ends without publishing."""

    AUTHORITY_REVOKED = "authority_revoked"
    BUSY_CONTENTION = "busy_contention"
    CANCELLED = "cancelled"
    CAPABILITY_DISABLED = "capability_disabled"
    CATALOGUE_CHANGED = "catalogue_changed"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    DEPENDENCIES_CHANGED = "dependencies_changed"
    FENCE_MISSING = "fence_missing"
    IMPLEMENTATION_CHANGED = "implementation_changed"
    INTERNAL_ERROR = "internal_error"
    LEASE_EXPIRED = "lease_expired"
    LEASE_LOST = "lease_lost"
    PLAN_CHANGED = "plan_changed"
    PUBLICATION_FENCE_FAILED = "publication_fence_failed"
    RESPONSE_RETIRED = "response_retired"
    SPEC_VERSION_STALE = "spec_version_stale"
    SQL_DEADLINE_EXCEEDED = "sql_deadline_exceeded"
    STORAGE_REFUSED = "storage_refused"
    WORKER_STOPPED = "worker_stopped"


RESPONSE_TRANSIENT_FAILURES = frozenset(
    {
        ResponseFailureCode.WORKER_STOPPED,
        ResponseFailureCode.BUSY_CONTENTION,
    }
)

SYSTEM_ATTEMPT_INTERRUPTIONS = frozenset(
    {
        ResponseFailureCode.IMPLEMENTATION_CHANGED,
        ResponseFailureCode.WORKER_STOPPED,
        ResponseFailureCode.LEASE_EXPIRED,
        ResponseFailureCode.LEASE_LOST,
    }
)

_SYSTEM_RETRYABLE_FAILURES = (
    RESPONSE_TRANSIENT_FAILURES
    | SYSTEM_ATTEMPT_INTERRUPTIONS
    | frozenset(
        {
            ResponseFailureCode.AUTHORITY_REVOKED,
            ResponseFailureCode.CAPABILITY_DISABLED,
            ResponseFailureCode.FENCE_MISSING,
            ResponseFailureCode.PUBLICATION_FENCE_FAILED,
        }
    )
)
_SYSTEM_RETRYABLE_STORAGE_REFUSALS = frozenset(
    {
        "retained_file_changed",
        "retained_reservation_already_used",
        "retained_reservation_inactive",
        "retained_reservation_missing",
        "retained_source_changed",
        "retained_storage_busy",
    }
)


def system_retryable_response_failure(code: str | None, storage_refusal: str | None) -> bool:
    """Decide whether the system can retry the failure with the same inputs."""
    if code == ResponseFailureCode.STORAGE_REFUSED:
        return storage_refusal in _SYSTEM_RETRYABLE_STORAGE_REFUSALS
    return code in _SYSTEM_RETRYABLE_FAILURES
