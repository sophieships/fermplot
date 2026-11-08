"""Response job states, their allowed moves and the closed set of failure codes."""

from enum import StrEnum
from types import MappingProxyType

from sqlalchemy import func

from app.core.clock import statement_time
from app.core.state_machine import Move, Predicate, StateMachine


class ResponseJobState(StrEnum):
    """Public lifecycle of one explicit scalar computation request."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ResponseJobActor(StrEnum):
    """Who may move a response job (``docs/contracts/scientific-response-jobs.md``)."""

    COMMAND = "command"
    WORKER = "worker"
    PUBLICATION = "publication"


class ResponseFailureCode(StrEnum):
    """Why a response job failed; also every reason its attempt ends without publishing."""

    AUTHORITY_REVOKED = "authority_revoked"
    BUSY_CONTENTION = "busy_contention"
    CANCELLED = "cancelled"
    CAPABILITY_DISABLED = "capability_disabled"
    CATALOGUE_CHANGED = "catalogue_changed"
    CHILD_IDENTITY_MISMATCH = "child_identity_mismatch"
    CHILD_START_FAILED = "child_start_failed"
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
    SUPERVISOR_LOST = "supervisor_lost"
    WORKER_STOPPED = "worker_stopped"


RESPONSE_TRANSIENT_FAILURES = frozenset({
    ResponseFailureCode.SUPERVISOR_LOST,
    ResponseFailureCode.LEASE_EXPIRED,
    ResponseFailureCode.WORKER_STOPPED,
    ResponseFailureCode.BUSY_CONTENTION,
    ResponseFailureCode.CATALOGUE_CHANGED,
})

RESPONSE_ATTEMPT_PUBLISHED = "published"
RESPONSE_ATTEMPT_REASONS = (RESPONSE_ATTEMPT_PUBLISHED, *ResponseFailureCode)

RESPONSE_JOB_TERMINAL = Predicate(
    frozenset({ResponseJobState.SUCCEEDED, ResponseJobState.FAILED, ResponseJobState.CANCELLED})
)

_COMMAND = frozenset({ResponseJobActor.COMMAND})
_WORKER = frozenset({ResponseJobActor.WORKER})
_PUBLICATION = frozenset({ResponseJobActor.PUBLICATION})

_ADVANCE = MappingProxyType({"control_revision": lambda entity: entity.control_revision + 1})
_CLAIM = MappingProxyType({**_ADVANCE, "attempt_count": lambda entity: entity.attempt_count + 1})
_FINISH = MappingProxyType({**_ADVANCE, "finished_at": lambda _entity: statement_time()})
_CANCEL = MappingProxyType({
    **_FINISH,
    "cancel_requested_at": lambda entity: func.coalesce(
        entity.cancel_requested_at, statement_time()
    ),
})

RESPONSE_JOB = StateMachine(
    name="response_job",
    states=frozenset(ResponseJobState),
    moves=(
        Move(ResponseJobState.QUEUED, ResponseJobState.RUNNING, _WORKER, _CLAIM),
        Move(ResponseJobState.QUEUED, ResponseJobState.CANCELLED, _COMMAND, _CANCEL),
        Move(ResponseJobState.RUNNING, ResponseJobState.QUEUED, _WORKER, _ADVANCE),
        Move(ResponseJobState.RUNNING, ResponseJobState.SUCCEEDED, _PUBLICATION, _FINISH),
        Move(ResponseJobState.RUNNING, ResponseJobState.FAILED, _WORKER, _FINISH),
        Move(ResponseJobState.RUNNING, ResponseJobState.CANCELLED, _WORKER, _CANCEL),
    ),
)
