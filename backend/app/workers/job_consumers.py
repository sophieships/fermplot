"""The claim, heartbeat, lapse, backend stop and finalisation of a response attempt.

A ``Consumer`` supplies the parts of the worker's attempt loop that belong to the
attempt's family.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, select as sql_select
from sqlalchemy.orm import Session

from app.core.clock import database_now
from app.core.null_text import nul_location
from app.core.response_job_status import ResponseFailureCode
from app.models.domain import ResponseJobAttempt
from app.services.attempt_state import LEASE_EXPIRED, lapse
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
