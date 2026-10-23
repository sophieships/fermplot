"""Contained child process that prepares and publishes one artifact materialization.

The child installs its non-renewable wall timer and reports its identity before it is
allowed to start; an EOF before ``GO`` ends it without any work. Preparation happens in a
read-only scientific snapshot with no write transaction open, whose database backend it
registers by exact identity so a supervisor or the watchdog can end it. Publication is a
separate short transaction that reauthorizes, fences the head and re-checks the input
vector.
"""

from __future__ import annotations

import json
import logging
import math
import os
import resource
import signal
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone
from time import monotonic
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db.database import ScientificReadUnavailable, scientific_read_session
from app.kernel.refusals import NotVisible
from app.services.artifact_kinds import prepare_artifact
from app.services.command_receipts import is_bounded_wait_error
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
from app.workers.process_identity import process_start_ticks
from app.workers.response_control import AttemptRefused, control_engine

logger = logging.getLogger(__name__)
EXIT_BEFORE_GO = 3
# The preview consumer's 1 GiB address-space ceiling: an artifact payload is capped at
# 5 MiB, so a child needing more than this is accumulating something it should not.
CHILD_ADDRESS_SPACE_BYTES = 1024**3


def _failure(code: str) -> dict:
    return {"outcome": "failed", "code": code, "transient": code in TRANSIENT_FAILURES}


def run_attempt(claim: ArtifactClaim, *, database_url: str, stop: threading.Event) -> dict:
    """Prepare and publish one claimed materialization, or report one closed failure.

    Preparation reads a fresh scientific snapshot with no write transaction open, and the
    credential is authorized both before that work and again inside the publication
    transaction.
    """
    now = datetime.now(timezone.utc)
    remaining = (claim.wall_deadline_at - now).total_seconds()
    if remaining <= 0:
        return _failure("deadline_exceeded")
    control = control_engine(database_url, f"fermplot-artifact-control:{claim.attempt_id}")
    science = control_engine(database_url, f"fermplot-artifact:{claim.attempt_id}")
    guard = ArtifactAttemptGuard(
        control, claim, stop=stop, wall_deadline_monotonic=monotonic() + remaining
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


def main(run: Callable[..., dict] = run_attempt) -> int:
    """Handshake with the supervisor, run the attempt after GO and report one outcome line."""
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    descriptor = json.loads(sys.stdin.readline())
    claim = ArtifactClaim(**_decoded(descriptor["claim"]))
    remaining = (claim.wall_deadline_at - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        return EXIT_BEFORE_GO
    address_space = int(descriptor["address_space_bytes"])
    resource.setrlimit(resource.RLIMIT_AS, (address_space, address_space))
    signal.alarm(max(1, math.ceil(remaining)))
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    sys.stdout.write(
        json.dumps({"pid": os.getpid(), "start_ticks": process_start_ticks(os.getpid())}) + "\n"
    )
    sys.stdout.flush()
    if sys.stdin.readline().strip() != "GO":
        return EXIT_BEFORE_GO
    outcome = run(claim, database_url=os.environ["DATABASE_URL"], stop=stop)
    sys.stdout.write(json.dumps(outcome) + "\n")
    sys.stdout.flush()
    return 0


def encode_claim(claim: ArtifactClaim) -> dict:
    """Render one claim as the JSON the supervisor hands to its child."""
    encoded = asdict(claim)
    for key, value in encoded.items():
        if isinstance(value, (datetime,)):
            encoded[key] = value.isoformat()
        elif key.endswith("_id") or key == "token":
            encoded[key] = None if value is None else str(value)
    return encoded


def _decoded(document: dict) -> dict:
    decoded = dict(document)
    for key in (
        "request_id",
        "attempt_id",
        "token",
        "workspace_id",
        "artifact_id",
        "target_version_id",
        "expected_head_materialization_id",
        "admission_id",
    ):
        value = decoded.get(key)
        decoded[key] = None if value is None else UUID(value)
    for key in ("sql_deadline_at", "wall_deadline_at"):
        decoded[key] = datetime.fromisoformat(decoded[key])
    return decoded


if __name__ == "__main__":
    raise SystemExit(main())
