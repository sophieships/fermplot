"""Prepare and publish one artifact materialization on a worker thread.

Preparation happens in a read-only scientific snapshot with no write transaction open,
whose database backend it registers so the watchdog can end it. Publication is a
separate short transaction that reauthorizes, fences the head and re-checks the input
vector.
"""

from __future__ import annotations

import logging
import threading
from time import monotonic

from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db.database import ScientificReadUnavailable, scientific_read_session
from app.kernel.refusals import NotVisible
from app.services.artifact_kinds import prepare_artifact
from app.kernel.database_waits import is_bounded_wait_error
from app.services.experiment_refusals import ExperimentRefused
from app.services.scientific_queries import QueryRefused
from app.workers.artifact_control import (
    TRANSIENT_FAILURES,
    ArtifactAttemptGuard,
    ArtifactClaim,
    PUBLISHED,
    publish_materialization,
    reauthorize,
)
from app.workers.response_control import AttemptRefused, control_engine

logger = logging.getLogger(__name__)


def _failure(code: str) -> dict:
    return {"outcome": "failed", "code": code, "transient": code in TRANSIENT_FAILURES}


def run_attempt(
    claim: ArtifactClaim,
    *,
    database_url: str,
    stop: threading.Event,
    wall_deadline_monotonic: float,
) -> dict:
    """Prepare and publish one claimed materialization, or report one closed failure.

    Preparation reads a fresh scientific snapshot with no write transaction open, and the
    credential is authorized both before that work and again inside the publication
    transaction.
    """
    if monotonic() >= wall_deadline_monotonic:
        return _failure("deadline_exceeded")
    control = control_engine(database_url, f"fermplot-artifact-control:{claim.attempt_id}")
    science = control_engine(database_url, f"fermplot-artifact:{claim.attempt_id}")
    guard = ArtifactAttemptGuard(
        control, claim, stop=stop, wall_deadline_monotonic=wall_deadline_monotonic
    )
    try:
        with Session(control) as db:
            actor = reauthorize(db, claim)
        guard.check_active()
        try:
            with scientific_read_session(science) as snapshot:
                guard.register_backend(snapshot.connection())
                prepared = prepare_artifact(snapshot, actor, claim.spec)
        finally:
            guard.clear_backend()
        guard.check_active()
        with Session(control) as db:
            materialization_id = publish_materialization(db, claim, prepared)
        return {"outcome": PUBLISHED, "materialization_id": str(materialization_id)}
    except AttemptRefused as refused:
        return _failure(refused.code)
    except ScientificReadUnavailable:
        return _failure("busy_contention")
    except QueryRefused:
        return _failure("scientific_query_refused")
    except ExperimentRefused as refused:
        return _failure(refused.code)
    except NotVisible:
        return _failure("not_found")
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _failure(str(detail.get("code", "preparation_refused")))
    except DBAPIError as exc:
        return _failure("busy_contention" if is_bounded_wait_error(exc) else "internal_error")
    except Exception:
        logger.exception("Materialization attempt %s failed", claim.attempt_id)
        return _failure("internal_error")
    finally:
        science.dispose()
        control.dispose()
