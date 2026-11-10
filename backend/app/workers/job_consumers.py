"""The claim, heartbeat, lapse, backend stop and finalisation of each attempt family.

The worker's attempt loop serves response jobs and artifact materializations alike; a
``Consumer`` supplies the parts that differ between them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, select as sql_select
from sqlalchemy.orm import Session

from app.core.clock import database_now
from app.core.null_text import nul_location
from app.core.response_job_status import ResponseFailureCode
from app.models.domain import ResponseJobAttempt
from app.services.attempt_state import LEASE_EXPIRED, lapse
from app.workers import artifact_control
from app.workers.artifact_control import ArtifactClaim
from app.workers.attempt_updates import bound_control_session
from app.workers.response_control import (
    PUBLISHED,
    ClaimedAttempt,
    claim_next_attempt,
    finalize_attempt,
    heartbeat_attempt,
    stop_registered_backend,
)

RESPONSE_ACTOR = "response-supervisor"
ARTIFACT_ACTOR = "artifact-supervisor"


@dataclass(frozen=True)
class Consumer:
    """The parts of an attempt loop that differ between attempt types.

    ``heartbeat`` returns a refusal code, ``PUBLISHED`` once the attempt has finished
    published and needs no further renewal, or None while the attempt may continue.
    ``lapse`` names the bound the database records as having run out first, if any.
    """

    claim_next: Callable[..., Any]
    heartbeat: Callable[[Engine, Any, int], str | None]
    lapse: Callable[[Engine, Any], str | None]
    stop_backend: Callable[[Engine, Any, bool], bool]
    report_valid: Callable[[dict], bool]
    finalize: Callable[..., str | None]


def _attempt_at_database_time(
    engine: Engine, claimed: ClaimedAttempt
) -> tuple[ResponseJobAttempt, datetime]:
    with Session(engine) as db:
        bound_control_session(db)
        attempt = db.execute(
            sql_select(ResponseJobAttempt).where(ResponseJobAttempt.id == claimed.attempt_id)
        ).scalar_one()
        moment = database_now(db)
        db.expunge(attempt)
    return attempt, moment


def _response_lapse(engine: Engine, claimed: ClaimedAttempt) -> str | None:
    return lapse(*_attempt_at_database_time(engine, claimed))


def _refusal_reason(engine: Engine, claimed: ClaimedAttempt) -> str | None:
    attempt, moment = _attempt_at_database_time(engine, claimed)
    if attempt.finished_at is not None and attempt.terminal_reason == PUBLISHED:
        return None
    if attempt.cancel_requested_at is not None:
        return "cancelled"
    return lapse(attempt, moment) or LEASE_EXPIRED


def _response_heartbeat(
    engine: Engine, claimed: ClaimedAttempt, _lease_seconds: int
) -> str | None:
    with Session(engine) as db:
        if heartbeat_attempt(db, claimed):
            return None
    return _refusal_reason(engine, claimed) or PUBLISHED


def _stop_response_backend(engine: Engine, claimed: ClaimedAttempt, terminate: bool) -> bool:
    attempt, _ = _attempt_at_database_time(engine, claimed)
    with Session(engine) as db:
        confirmed = stop_registered_backend(db, attempt, terminate=terminate)
        db.commit()
    return confirmed


def _response_report_valid(report: dict) -> bool:
    detail = report.get("detail")
    if nul_location(detail) is not None:
        return False
    if report.get("outcome") == PUBLISHED:
        return type(report.get("pointer_advanced")) is bool
    return report.get("code") in _FAILURE_CODES and (detail is None or isinstance(detail, dict))


_FAILURE_CODES = frozenset(ResponseFailureCode)


def _finalize_response(
    db: Session, claimed: ClaimedAttempt, *, detail: dict | None, **outcome
) -> str | None:
    return finalize_attempt(
        db, job_id=claimed.job_id, detail=detail, actor_name=RESPONSE_ACTOR, **outcome
    )


RESPONSE_CONSUMER = Consumer(
    claim_next=claim_next_attempt,
    heartbeat=_response_heartbeat,
    lapse=_response_lapse,
    stop_backend=_stop_response_backend,
    report_valid=_response_report_valid,
    finalize=_finalize_response,
)


def _artifact_heartbeat(engine: Engine, claim: ArtifactClaim, lease_seconds: int) -> str | None:
    with Session(engine) as db:
        renewed = artifact_control.heartbeat_attempt(db, claim, lease_seconds=lease_seconds)
        bound_control_session(db)
        reason = artifact_control.attempt_refused(db, claim)
    if not renewed:
        return reason or "lease_expired"
    return reason


def _artifact_lapse(engine: Engine, claim: ArtifactClaim) -> str | None:
    with Session(engine) as db:
        bound_control_session(db)
        return artifact_control.attempt_lapse(db, claim)


def _stop_artifact_backend(engine: Engine, claim: ArtifactClaim, terminate: bool) -> bool:
    with Session(engine) as db:
        bound_control_session(db)
        confirmed = artifact_control.stop_artifact_backend(
            db, claim.attempt_id, claim.token, terminate=terminate
        )
        db.commit()
    return confirmed


def _artifact_report_valid(report: dict) -> bool:
    if report.get("outcome") != artifact_control.PUBLISHED:
        return True
    if not isinstance(report.get("materialization_id"), str):
        return False
    try:
        UUID(report["materialization_id"])
    except ValueError:
        return False
    return True


def _finalize_artifact(
    db: Session, claim: ArtifactClaim, *, detail: dict | None, **outcome
) -> str | None:
    return artifact_control.finalize_attempt(
        db, request_id=claim.request_id, actor_name=ARTIFACT_ACTOR, **outcome
    )


ARTIFACT_CONSUMER = Consumer(
    claim_next=artifact_control.claim_next_request,
    heartbeat=_artifact_heartbeat,
    lapse=_artifact_lapse,
    stop_backend=_stop_artifact_backend,
    report_valid=_artifact_report_valid,
    finalize=_finalize_artifact,
)
