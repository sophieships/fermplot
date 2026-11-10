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
import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import Engine, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.authorization import assert_live_workspace_authority
from app.core.capabilities import require_capability_enabled
from app.core.env import env_float, env_int
from app.core.response_job_status import (
    RESPONSE_TRANSIENT_FAILURES,
    ResponseFailureCode,
    ResponseJobState,
)
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.models.domain import Experiment, ExperimentResponseSpecVersion, ResponseJob, Run
from app.schemas.scientific_specs import ScientificSpecV1
from app.kernel.database_waits import is_bounded_wait_error
from app.services.experiment_responses import latest_spec_version
from app.services.initiating_authority import (
    INITIATING_AUTHORITY_FIELDS,
    restore_initiating_authority,
)
from app.services.pilot_catalogue_plans import active_plan, registered_plan
from app.services.retained_execution import (
    RESOLVER_IMPLEMENTATION_DIGEST,
    begin_retained_publication,
    prepare_retained_scalar,
    publish_retained_scalar,
)
from app.services.retained_storage import (
    RetainedStorageError,
    abandon_scientific_reservation,
    reserve_scientific_storage,
    retained_file_exclusion,
)
from app.services.scientific_catalog import CatalogueEpochChanged, read_catalog_epoch
from app.services.scientific_methods import IMPLEMENTATION_DIGEST
from app.workers.attempt_updates import CONTROL_LOCK_TIMEOUT_MS, bound_control_session
from app.workers.child_handshake import await_go
from app.workers.response_control import (
    AttemptRefused,
    ClaimedAttempt,
    PublishedOutcome,
    ResponseAttemptGuard,
    control_engine,
    publish_job_outcome,
)

logger = logging.getLogger(__name__)
PUBLICATION_BUDGET_MS = 60_000
EXIT_BEFORE_GO = 3


def lease_and_heartbeat_seconds() -> tuple[int, float]:
    """Read the response attempt lease and heartbeat interval from the environment."""
    policy = FAMILY_POLICIES["response"]
    lease = env_int(
        "RESPONSE_ATTEMPT_LEASE_SECONDS", default=policy.lease_seconds, minimum=0, blank="default"
    )
    heartbeat = env_float(
        "RESPONSE_HEARTBEAT_SECONDS", default=policy.heartbeat_seconds, minimum=0, blank="default"
    )
    return lease, heartbeat


def require_lease_outlasts_publication() -> None:
    """Refuse a lease that lapses while a publication holds the attempt row past one heartbeat.

    Raises:
        RuntimeError: When the lease is not longer than the publication lock bound plus
            one heartbeat interval.
    """
    lease, heartbeat = lease_and_heartbeat_seconds()
    publication = PUBLICATION_BUDGET_MS / 1000
    if not lease > publication + heartbeat:
        raise RuntimeError(
            f"RESPONSE_ATTEMPT_LEASE_SECONDS {lease} must be longer than the {publication:g} s"
            f" publication lock bound plus RESPONSE_HEARTBEAT_SECONDS {heartbeat:g}"
        )


def _failure(code: ResponseFailureCode, **detail: object) -> dict:
    outcome = {
        "outcome": "failed",
        "code": code,
        "transient": code in RESPONSE_TRANSIENT_FAILURES,
    }
    return {**outcome, "detail": detail} if detail else outcome


def run_attempt(
    claimed: ClaimedAttempt,
    *,
    database_url: str,
    storage_root: Path,
    max_retained_bytes: int,
    stop: threading.Event,
    wall_deadline_monotonic: float,
) -> dict:
    """Prepare and publish one attempt; return the JSON-safe outcome for the supervisor.

    The SQL deadline sits as far before ``wall_deadline_monotonic`` as the claim set it.
    """
    if monotonic() >= wall_deadline_monotonic:
        return _failure(ResponseFailureCode.DEADLINE_EXCEEDED)
    control = control_engine(database_url, f"fermplot-response-control:{claimed.attempt_id}")
    science = control_engine(database_url, f"fermplot-response:{claimed.attempt_id}")
    guard = ResponseAttemptGuard(
        control, claimed, stop=stop, wall_deadline_monotonic=wall_deadline_monotonic
    )
    reservation_id = None
    committed = False
    try:
        actor, spec, plan, dependencies = _resolve_attempt(control, claimed)
        guard.check_active()
        reservation_id = reserve_scientific_storage(
            science,
            actor,
            request_id=claimed.job_id,
            attempt_id=claimed.attempt_id,
            max_bytes=max_retained_bytes,
            storage_root=storage_root,
        )
        prepared = prepare_retained_scalar(
            science,
            actor,
            claimed.run_id,
            spec,
            reservation_id,
            guard,
            catalogue_plan=plan,
            storage_root=storage_root,
        )
        if dependencies is not None and dependencies != (
            int(prepared.context.run_revision),
            prepared.context.catalogue_epoch,
            prepared.context.resolver_implementation_digest,
        ):
            raise AttemptRefused(ResponseFailureCode.DEPENDENCIES_CHANGED)
        guard.check_active()
        paths = tuple(storage_root / proof.storage_key for proof in prepared.file_proofs)
        with retained_file_exclusion(storage_root, paths):
            with Session(control) as db:
                with transaction_budget(
                    db.connection(),
                    timeout_ms=PUBLICATION_BUDGET_MS,
                    lock_timeout_ms=CONTROL_LOCK_TIMEOUT_MS,
                ):
                    publication = begin_retained_publication(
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
                    published = publish_retained_scalar(db, publication, guard)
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
                    committed = True
        return {"outcome": "published", "pointer_advanced": advanced}
    except AttemptRefused as exc:
        return _failure(ResponseFailureCode(exc.code))
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _failure(
            ResponseFailureCode.CAPABILITY_DISABLED
            if detail.get("code") == "capability_unavailable"
            else ResponseFailureCode.AUTHORITY_REVOKED
        )
    except CatalogueEpochChanged:
        return _failure(ResponseFailureCode.CATALOGUE_CHANGED)
    except RetainedStorageError as exc:
        logger.warning("Attempt %s refused by retained storage: %s", claimed.attempt_id, exc)
        return _failure(ResponseFailureCode.STORAGE_REFUSED, refusal=exc.code, **exc.detail)
    except TransactionBudgetExceeded:
        return _failure(ResponseFailureCode.BUSY_CONTENTION)
    except DBAPIError as exc:
        if is_bounded_wait_error(exc):
            return _failure(ResponseFailureCode.BUSY_CONTENTION)
        logger.exception("Attempt %s failed in the database", claimed.attempt_id)
        return _failure(ResponseFailureCode.INTERNAL_ERROR)
    except Exception:
        logger.exception("Attempt %s failed", claimed.attempt_id)
        return _failure(ResponseFailureCode.INTERNAL_ERROR)
    finally:
        if reservation_id is not None and not committed:
            try:
                abandon_scientific_reservation(
                    science, claimed.workspace_id, reservation_id, storage_root=storage_root
                )
            except Exception:
                logger.warning(
                    "Failed attempt reservation %s requires reconciliation",
                    reservation_id,
                    exc_info=True,
                )
        science.dispose()
        control.dispose()


def _resolve_attempt(control: Engine, claimed: ClaimedAttempt):
    """Recheck live initiating authority, capability, method, plan and version before work."""
    with Session(control) as db:
        bound_control_session(db)
        job = db.get(ResponseJob, claimed.job_id)
        if job is None or job.state != ResponseJobState.RUNNING:
            raise AttemptRefused(ResponseFailureCode.CANCELLED)
        fields = {name: getattr(job, name) for name in INITIATING_AUTHORITY_FIELDS}
        actor = restore_initiating_authority(db, workspace_id=job.workspace_id, fields=fields)
        assert_live_workspace_authority(db, actor, "scientist")
        require_capability_enabled("responses")
        if (
            job.implementation_digest != IMPLEMENTATION_DIGEST
            or (job.resolver_implementation_digest is not None
                and job.resolver_implementation_digest != RESOLVER_IMPLEMENTATION_DIGEST)
        ):
            raise AttemptRefused(ResponseFailureCode.IMPLEMENTATION_CHANGED)
        if job.dependency_digest is not None and (
            db.scalar(select(Run.data_revision).where(
                Run.id == job.run_id, Run.workspace_id == job.workspace_id,
            )) != job.run_data_revision or read_catalog_epoch(db) != job.catalogue_epoch
        ):
            raise AttemptRefused(ResponseFailureCode.DEPENDENCIES_CHANGED)
        plan = active_plan(db)
        if plan is None or plan.registration.id != job.plan_registration_id:
            raise AttemptRefused(ResponseFailureCode.PLAN_CHANGED)
        version = db.get(ExperimentResponseSpecVersion, job.spec_version_id)
        if version is None or latest_spec_version(db, job.response_id).id != version.id:
            raise AttemptRefused(ResponseFailureCode.SPEC_VERSION_STALE)
        spec = ScientificSpecV1.model_validate_json(json.dumps(version.spec))
        catalogue_plan = registered_plan(plan.registration)
        dependencies = (
            (job.run_data_revision, job.catalogue_epoch, job.resolver_implementation_digest)
            if job.dependency_digest is not None else None
        )
        db.rollback()
    return actor, spec, catalogue_plan, dependencies


def main(run: Callable[..., dict] = run_attempt) -> int:
    """Handshake with the supervisor, run the attempt after GO and report one outcome line.

    ``run`` receives the claimed attempt and keyword arguments ``database_url``,
    ``storage_root``, ``max_retained_bytes``, ``stop`` and ``wall_deadline_monotonic``;
    the containment suite substitutes scripted work while keeping this exact handshake,
    address-space cap and timer.
    """
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    descriptor = json.loads(sys.stdin.readline())
    claimed = ClaimedAttempt.from_dict(descriptor["attempt"])
    deadline = float(descriptor["wall_deadline_monotonic"])
    stop = await_go(deadline, int(descriptor["work_address_space_bytes"]))
    if stop is None:
        return EXIT_BEFORE_GO
    outcome = run(
        claimed,
        database_url=os.environ["DATABASE_URL"],
        storage_root=Path(descriptor["storage_root"]),
        max_retained_bytes=int(descriptor["max_retained_bytes"]),
        stop=stop,
        wall_deadline_monotonic=deadline,
    )
    sys.stdout.write(json.dumps(outcome) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
