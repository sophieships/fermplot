"""The registry of job kinds: what each runs, how long it may, and which slots it takes."""

from __future__ import annotations

from collections.abc import Callable, Container
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.attempt_policies import FamilyPolicy
from app.models.domain import Job


@dataclass(frozen=True)
class JobKind:
    """One kind of background work.

    Attributes:
        name: The ``jobs.kind`` value.
        body: Runs one claim. It receives the ``JobClaim`` and keyword arguments ``stop``
            and ``wall_deadline_monotonic``, which is None when the policy sets no wall
            deadline. It ends the job through ``job_queue.finish`` or
            ``job_queue.release`` in its own transaction, or raises ``JobRefused`` with a
            failure code for the loop to release the job with.
        policy: Lease, heartbeat, deadlines, attempt limit and backoff.
        retryable: Failure codes after which the job returns to the queue.
        slot_pool: Kinds that name the same pool share its slots.
        slots_per_workspace: Jobs of the pool one workspace may run at once, or None
            when only ``admit`` limits the kind.
        admit: Called in the claim's transaction with the locked queued job; False
            leaves that job queued and the claim tries the workspace's next one.
        release: Called in the transaction that frees the job's slot.
        claimed: Called in the claim's transaction with the job it moved to ``running``.
        settled: Called in the transaction that requeues, fails or cancels a claimed job,
            with the code its claim ended with.
        poll_seconds: How long the kind's loop waits after a claim that found no job.
        poll_setting: Environment variable an operator sets to change ``poll_seconds``.
        enabled: False while the kind's feature is off; its jobs then stay queued.
        finishes_on_stop: True when the worker lets a claim finish while it stops; the
            loop then does not refuse it with ``worker_stopped``.
        heartbeat_failure_exits: True when a heartbeat that raises ends the worker
            process with exit code 70, and a heartbeat that finds the job row held by
            another transaction skips that beat; otherwise the lease bounds the job.
        configure: Returns the kind with the policy and body the environment sets, for
            the worker that runs it; it raises on a setting it refuses.
    """

    name: str
    body: Callable[..., Any]
    policy: FamilyPolicy
    retryable: Container[str] = frozenset()
    slot_pool: str | None = None
    slots_per_workspace: int | None = None
    admit: Callable[[Session, Job], bool] | None = None
    release: Callable[[Session, Job], None] | None = None
    claimed: Callable[[Session, Job], None] | None = None
    settled: Callable[[Session, Job, str], None] | None = None
    poll_seconds: float = 5.0
    poll_setting: str | None = None
    enabled: Callable[[], bool] | None = None
    finishes_on_stop: bool = False
    heartbeat_failure_exits: bool = False
    configure: Callable[[JobKind], JobKind] | None = None

    @property
    def pool(self) -> str:
        """Return the slot pool, which is the kind's own when it names none."""
        return self.slot_pool or self.name

    @property
    def lease_seconds(self) -> int:
        """Return how long a claim stays valid without a heartbeat.

        Raises:
            ValueError: The kind's policy holds no lease.
        """
        if self.policy.lease_seconds is None:
            raise ValueError(f"job kind {self.name} needs a lease")
        return self.policy.lease_seconds

    @property
    def wall_deadline_seconds(self) -> int:
        """Return how long one claim may run in all.

        Raises:
            ValueError: The kind's policy sets no wall deadline.
        """
        if self.policy.wall_deadline_seconds is None:
            raise ValueError(f"job kind {self.name} needs a wall deadline")
        return self.policy.wall_deadline_seconds


_KINDS: dict[str, JobKind] = {}


def register_kind(kind: JobKind) -> JobKind:
    """Add ``kind`` to the registry.

    Raises:
        ValueError: The name is taken, the policy has no lease, or the kind's pool
            already has another slot limit.
    """
    if kind.name in _KINDS:
        raise ValueError(f"job kind {kind.name} is already registered")
    if kind.lease_seconds < 1:
        raise ValueError(f"job kind {kind.name} needs a lease of at least one second")
    if any(
        other.slots_per_workspace != kind.slots_per_workspace for other in pool_kinds(kind.pool)
    ):
        raise ValueError(f"slot pool {kind.pool} already has another limit")
    _KINDS[kind.name] = kind
    return kind


def registered_kinds() -> tuple[JobKind, ...]:
    """Return every registered kind, in registration order."""
    return tuple(_KINDS.values())


def kind_named(name: str) -> JobKind:
    """Return the registered kind of that name.

    Raises:
        KeyError: No kind of that name is registered.
    """
    return _KINDS[name]


def pool_kinds(pool: str) -> tuple[JobKind, ...]:
    """Return the registered kinds that share ``pool``."""
    return tuple(kind for kind in _KINDS.values() if kind.pool == pool)
