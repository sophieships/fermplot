"""Job states, their allowed moves and the codes the queue itself ends a lease with."""

from enum import StrEnum
from types import MappingProxyType
from typing import Literal

from sqlalchemy import func

from app.core.clock import statement_time
from app.core.state_machine import Move, Predicate, StateMachine

JobStateName = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class JobState(StrEnum):
    """Lifecycle of one row of ``jobs``."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobActor(StrEnum):
    """Who may move a job (``docs/contracts/scientific-response-jobs.md``)."""

    COMMAND = "command"
    WORKER = "worker"


class JobRefusal(StrEnum):
    """Why the queue refuses a lease; a kind adds its own failure codes beside these."""

    LEASE_LOST = "lease_lost"
    LEASE_EXPIRED = "lease_expired"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    CANCELLED = "cancelled"


JOB_TERMINAL = Predicate(frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED}))
JOB_LIVE = Predicate(frozenset({JobState.QUEUED, JobState.RUNNING}))

LEASE_COLUMNS = ("lease_token", "lease_owner", "lease_expires_at", "claimed_at")
DEADLINE_COLUMNS = ("sql_deadline_at", "wall_deadline_at")

_COMMAND = frozenset({JobActor.COMMAND})
_WORKER = frozenset({JobActor.WORKER})

_ADVANCE = MappingProxyType({"control_revision": lambda entity: entity.control_revision + 1})
_CLAIM = MappingProxyType(
    {
        **_ADVANCE,
        "attempt_count": lambda entity: entity.attempt_count + 1,
    }
)
_UNLEASE = MappingProxyType(
    {
        **_ADVANCE,
        **{name: lambda _entity: None for name in (*LEASE_COLUMNS, *DEADLINE_COLUMNS)},
    }
)
_FINISH = MappingProxyType({**_UNLEASE, "finished_at": lambda _entity: statement_time()})
_CANCEL = MappingProxyType(
    {
        "cancel_requested_at": lambda entity: func.coalesce(
            entity.cancel_requested_at, statement_time()
        ),
    }
)

JOB = StateMachine(
    name="job",
    states=frozenset(JobState),
    moves=(
        Move(
            JobState.QUEUED,
            JobState.RUNNING,
            _WORKER,
            _CLAIM,
            chosen=frozenset(LEASE_COLUMNS),
        ),
        Move(
            JobState.QUEUED,
            JobState.CANCELLED,
            _COMMAND,
            MappingProxyType(
                {
                    **_ADVANCE,
                    "finished_at": lambda _entity: statement_time(),
                    **_CANCEL,
                }
            ),
        ),
        Move(JobState.RUNNING, JobState.QUEUED, _WORKER, _UNLEASE, chosen=frozenset({"run_after"})),
        Move(JobState.RUNNING, JobState.SUCCEEDED, _WORKER, _FINISH),
        Move(JobState.RUNNING, JobState.FAILED, _WORKER, _FINISH, chosen=frozenset({"error_code"})),
        Move(
            JobState.RUNNING,
            JobState.CANCELLED,
            _WORKER,
            MappingProxyType({**_FINISH, **_CANCEL}),
        ),
    ),
)
