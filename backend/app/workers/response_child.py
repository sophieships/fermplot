"""Contained child process that prepares and publishes one response attempt.

The child installs its non-renewable wall timer and reports its identity before it is
allowed to start; an EOF before ``GO`` ends it without any work. It then reserves
retained storage, runs the retained-execution service under the attempt guard, and
publishes the execution, current pointer, job state and audit in one transaction. The
outcome is reported to the supervisor as one JSON line; every failure is a closed code.
"""

from __future__ import annotations

import json
import logging
import math
import os
import signal
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy import Engine, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.authorization import assert_live_workspace_authority
from app.core.capabilities import require_capability_enabled
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.models.domain import Experiment, ExperimentResponseSpecVersion, ResponseJob
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.command_receipts import is_bounded_wait_error
from app.services.initiating_authority import restore_initiating_authority
from app.services.pilot_catalogue_plans import active_plan
from app.services.retained_storage import RetainedStorageError, retained_file_exclusion
from app.services.scientific_catalog import CatalogueEpochChanged
from app.services.scientific_methods import IMPLEMENTATION_DIGEST
from app.workers.process_identity import process_start_ticks
from app.workers.response_control import (
    CONTROL_LOCK_TIMEOUT_MS,
    TRANSIENT_FAILURES,
    AttemptRefused,
    ClaimedAttempt,
    PublishedOutcome,
    ResponseAttemptGuard,
    bound_control_session,
    control_engine,
    publish_job_outcome,
)

logger = logging.getLogger(__name__)
PUBLICATION_BUDGET_MS = 60_000
EXIT_BEFORE_GO = 3
_AUTHORITY_FIELDS = (
    "principal_id",
    "principal_type",
    "actor_name",
    "credential_kind",
    "session_id",
    "credential_expires_at",
    "api_key_fingerprint",
)


@dataclass(frozen=True)
class RetainedEvaluation:
    """The retained-execution service entry points this child drives."""

    reserve: Callable[..., Any]
    prepare: Callable[..., Any]
    begin_publication: Callable[..., Any]
    publish: Callable[..., Any]


def load_retained_evaluation() -> RetainedEvaluation:
    """Import the retained-execution service or refuse the attempt permanently.

    Raises:
        AttemptRefused: ``evaluation_unavailable`` when the service is not installed.
    """
    try:
        from app.services import retained_execution
        from app.services.retained_storage import reserve_scientific_storage
    except ImportError as exc:
        raise AttemptRefused("evaluation_unavailable") from exc
    return RetainedEvaluation(
        reserve=reserve_scientific_storage,
        prepare=retained_execution.prepare_retained_scalar,
        begin_publication=retained_execution.begin_retained_publication,
        publish=retained_execution.publish_retained_scalar,
    )


def _failure(code: str) -> dict:
    return {"outcome": "failed", "code": code, "transient": code in TRANSIENT_FAILURES}


def run_attempt(
    claimed: ClaimedAttempt,
    *,
    database_url: str,
    storage_root: Path,
    max_retained_bytes: int,
    stop: threading.Event,
    evaluation: RetainedEvaluation | None = None,
) -> dict:
    """Prepare and publish one attempt; return the JSON-safe outcome for the supervisor."""
    remaining = (claimed.wall_deadline_at - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        return _failure("deadline_exceeded")
    control = control_engine(database_url, f"fermplot-response-control:{claimed.attempt_id}")
    science = control_engine(database_url, f"fermplot-response:{claimed.attempt_id}")
    guard = ResponseAttemptGuard(
        control, claimed, stop=stop, wall_deadline_monotonic=monotonic() + remaining
    )
    try:
        actor, spec, plan = _resolve_attempt(control, claimed)
        guard.check_active()
        service = evaluation or load_retained_evaluation()
        reservation_id = service.reserve(
            science,
            actor,
            request_id=claimed.job_id,
            attempt_id=claimed.attempt_id,
            max_bytes=max_retained_bytes,
            storage_root=storage_root,
        )
        prepared = service.prepare(
            science,
            actor,
            claimed.run_id,
            spec,
            reservation_id,
            guard,
            catalogue_plan=plan,
            storage_root=storage_root,
        )
        guard.check_active()
        paths = tuple(storage_root / proof.storage_key for proof in prepared.file_proofs)
        with retained_file_exclusion(storage_root, paths):
            with Session(control) as db:
                with transaction_budget(
                    db.connection(),
                    timeout_ms=PUBLICATION_BUDGET_MS,
                    lock_timeout_ms=CONTROL_LOCK_TIMEOUT_MS,
                ):
                    publication = service.begin_publication(
                        db, actor, prepared, storage_root=storage_root
                    )
                    db.execute(
                        select(Experiment.id)
                        .where(
                            Experiment.id == claimed.experiment_id,
                            Experiment.workspace_id == claimed.workspace_id,
                        )
                        .with_for_update(read=True)
                    ).scalar_one()
                    published = service.publish(db, publication, guard)
                    advanced = publish_job_outcome(
                        db,
                        guard,
                        PublishedOutcome(
                            execution_id=published.execution_id,
                            result_id=published.result_id,
                            manifest_id=published.manifest_id,
                            run_revision=int(published.run_revision),
                            catalog_epoch=published.catalog_epoch,
                            generation_matches=published.generation_matches,
                        ),
                        actor,
                    )
                    db.commit()
        return {"outcome": "published", "pointer_advanced": advanced}
    except AttemptRefused as exc:
        return _failure(exc.code)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        code = detail.get("code")
        return _failure(
            "capability_disabled" if code == "capability_unavailable" else "authority_revoked"
        )
    except CatalogueEpochChanged:
        return _failure("catalogue_changed")
    except RetainedStorageError as exc:
        logger.warning("Attempt %s refused by retained storage: %s", claimed.attempt_id, exc)
        return _failure("storage_refused")
    except TransactionBudgetExceeded:
        return _failure("busy_contention")
    except DBAPIError as exc:
        if is_bounded_wait_error(exc):
            return _failure("busy_contention")
        logger.exception("Attempt %s failed in the database", claimed.attempt_id)
        return _failure("internal_error")
    except Exception:
        logger.exception("Attempt %s failed", claimed.attempt_id)
        return _failure("internal_error")
    finally:
        science.dispose()
        control.dispose()


def _resolve_attempt(control: Engine, claimed: ClaimedAttempt):
    """Recheck live initiating authority, capability, method, plan and version before work."""
    with Session(control) as db:
        bound_control_session(db)
        job = db.get(ResponseJob, claimed.job_id)
        if job is None or job.state != "running":
            raise AttemptRefused("cancelled")
        fields = {name: getattr(job, name) for name in _AUTHORITY_FIELDS}
        actor = restore_initiating_authority(db, workspace_id=job.workspace_id, fields=fields)
        assert_live_workspace_authority(db, actor, "scientist")
        require_capability_enabled("responses")
        if job.implementation_digest != IMPLEMENTATION_DIGEST:
            raise AttemptRefused("implementation_changed")
        plan = active_plan(db)
        if plan is None or plan.registration.id != job.plan_registration_id:
            raise AttemptRefused("plan_changed")
        version = db.get(ExperimentResponseSpecVersion, job.spec_version_id)
        latest = db.execute(
            select(ExperimentResponseSpecVersion.id)
            .where(ExperimentResponseSpecVersion.response_id == job.response_id)
            .order_by(ExperimentResponseSpecVersion.version.desc())
            .limit(1)
        ).scalar_one()
        if version is None or latest != version.id:
            raise AttemptRefused("spec_version_stale")
        spec = ScientificSpecV1.model_validate(version.spec)
        catalogue_plan = PilotCataloguePlan.model_validate(plan.registration.plan)
        db.rollback()
    return actor, spec, catalogue_plan


def main(run: Callable[..., dict] = run_attempt) -> int:
    """Handshake with the supervisor, run the attempt after GO and report one outcome line.

    ``run`` receives the claimed attempt and keyword arguments ``database_url``,
    ``storage_root``, ``max_retained_bytes`` and ``stop``; the containment suite
    substitutes scripted work while keeping this exact handshake and timer.
    """
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    descriptor = json.loads(sys.stdin.readline())
    claimed = ClaimedAttempt.from_dict(descriptor["attempt"])
    remaining = (claimed.wall_deadline_at - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        return EXIT_BEFORE_GO
    # SIGALRM keeps its default disposition, so this timer ends the process even when
    # both control processes are gone; nothing here ever calls alarm() again.
    signal.alarm(max(1, math.ceil(remaining)))
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    sys.stdout.write(
        json.dumps({"pid": os.getpid(), "start_ticks": process_start_ticks(os.getpid())}) + "\n"
    )
    sys.stdout.flush()
    if sys.stdin.readline().strip() != "GO":
        return EXIT_BEFORE_GO
    outcome = run(
        claimed,
        database_url=os.environ["DATABASE_URL"],
        storage_root=Path(descriptor["storage_root"]),
        max_retained_bytes=int(descriptor["max_retained_bytes"]),
        stop=stop,
    )
    sys.stdout.write(json.dumps(outcome) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
