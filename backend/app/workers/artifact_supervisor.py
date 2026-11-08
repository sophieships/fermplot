"""The artifact materialization consumer of the response supervisor.

A third typed consumer on the response runtime, beside the durable scalar supervisor and
the preview consumer. It shares that runtime's supervisor, process identity, watchdog and
restart policy, and keeps its own claim fences, heartbeat and address-space cap.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.workers.artifact_child import CHILD_WORK_ADDRESS_SPACE_BYTES, encode_claim
from app.workers.artifact_control import (
    PUBLISHED,
    ArtifactClaim,
    attempt_lapse,
    attempt_refused,
    claim_next_request,
    finalize_attempt,
    heartbeat_attempt,
    record_child_identity,
    stop_artifact_backend,
)
from app.workers.attempt_updates import bound_control_session
from app.workers.response_supervisor import Consumer, run

CHILD_MODULE = "app.workers.artifact_child"
SUPERVISOR_ACTOR = "artifact-supervisor"


def _heartbeat(engine: Engine, claim: ArtifactClaim, lease_seconds: int) -> str | None:
    with Session(engine) as db:
        renewed = heartbeat_attempt(db, claim, lease_seconds=lease_seconds)
        bound_control_session(db)
        reason = attempt_refused(db, claim)
    if not renewed:
        return reason or "lease_expired"
    return reason


def _lapse(engine: Engine, claim: ArtifactClaim) -> str | None:
    with Session(engine) as db:
        bound_control_session(db)
        return attempt_lapse(db, claim)


def _stop_backend(engine: Engine, claim: ArtifactClaim, terminate: bool) -> bool:
    with Session(engine) as db:
        bound_control_session(db)
        confirmed = stop_artifact_backend(db, claim.attempt_id, claim.token, terminate=terminate)
        db.commit()
    return confirmed


def _report_valid(report: dict) -> bool:
    if report.get("outcome") != PUBLISHED:
        return True
    if not isinstance(report.get("materialization_id"), str):
        return False
    try:
        UUID(report["materialization_id"])
    except ValueError:
        return False
    return True


def _finalize(db: Session, claim: ArtifactClaim, *, detail: dict | None, **outcome) -> str | None:
    return finalize_attempt(
        db, request_id=claim.request_id, actor_name=SUPERVISOR_ACTOR, **outcome
    )


ARTIFACT_CONSUMER = Consumer(
    child_module=CHILD_MODULE,
    work_address_space_bytes=CHILD_WORK_ADDRESS_SPACE_BYTES,
    claim_next=claim_next_request,
    descriptor=lambda claim: {"claim": encode_claim(claim)},
    record_child_identity=record_child_identity,
    heartbeat=_heartbeat,
    lapse=_lapse,
    stop_backend=_stop_backend,
    report_valid=_report_valid,
    finalize=_finalize,
)


def main() -> int:
    """Run the artifact materialization consumer."""
    from app.workers.response_runtime import build_artifact_supervisor

    return run(build_artifact_supervisor)


if __name__ == "__main__":
    raise SystemExit(main())
