"""Contained child process that evaluates one unsaved response specification.

The child arms its non-renewable wall timer and caps its own address space before it
reports its identity; an EOF before ``GO`` ends it without any work. It then rereads the
ephemeral control row, restores and rechecks the initiating authority, and runs the same
streaming evaluator core the durable path uses. It writes no domain row of any kind and
reports one JSON line: a detached preview, or a closed refusal that carries no payload.
"""

from __future__ import annotations

import hashlib
import logging
import os
import resource
import signal
import sys
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Engine, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.authorization import assert_live_workspace_authority
from app.core.capabilities import require_capability_enabled
from app.db.transaction_budget import TransactionBudgetExceeded
from app.models.domain import Experiment, ScientificPreviewAttempt
from app.schemas.response_input_discovery import ResponseInputStudy
from app.schemas.response_preview import (
    PreviewChildFailure,
    PreviewChildIdentity,
    PreviewChildSuccess,
    PreviewClaim,
    PreviewDescriptor,
    ResponsePreview,
    ResponsePreviewRequest,
)
from app.schemas.retained_inputs import canonical_retained_bytes
from app.services.command_receipts import is_bounded_wait_error
from app.services.initiating_authority import restore_initiating_authority
from app.services.pilot_catalogue_plans import active_plan, registered_plan
from app.services.response_preview import request_digest
from app.services.retained_execution import prepare_scalar_preview
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_catalog import CatalogueEpochChanged
from app.workers.attempt_updates import bound_control_session
from app.workers.preview_control import (
    PreviewGuard,
    storage_refusal_code,
)
from app.workers.process_identity import process_start_ticks
from app.workers.response_control import (
    AttemptRefused,
    control_engine,
)

logger = logging.getLogger(__name__)
EXIT_BEFORE_GO = 3
MAX_DESCRIPTOR_BYTES = 8192
_AUTHORITY_FIELDS = (
    "principal_id",
    "principal_type",
    "actor_name",
    "credential_kind",
    "session_id",
    "credential_expires_at",
    "api_key_fingerprint",
)


def _study(db: Session, claim: PreviewClaim) -> ResponseInputStudy:
    row = db.execute(
        select(Experiment.id, Experiment.record_revision, Experiment.context_revision).where(
            Experiment.id == claim.experiment_id, Experiment.workspace_id == claim.workspace_id
        )
    ).one_or_none()
    if row is None:
        raise AttemptRefused("preview_context_changed")
    return ResponseInputStudy(
        experiment_id=row.id,
        record_revision=str(row.record_revision),
        context_revision=str(row.context_revision),
    )


def _resolve_preview(control: Engine, claim: PreviewClaim):
    """Recheck live authority, capability and plan, and reread the exact admitted request."""
    with Session(control) as db:
        bound_control_session(db)
        preview = db.execute(
            select(ScientificPreviewAttempt).where(
                ScientificPreviewAttempt.id == claim.preview_id,
                ScientificPreviewAttempt.token == claim.token,
                ScientificPreviewAttempt.cancel_requested_at.is_(None),
                ScientificPreviewAttempt.finished_at.is_(None),
            )
        ).scalar_one_or_none()
        if preview is None:
            raise AttemptRefused("preview_cancelled")
        fields = {name: getattr(preview, name) for name in _AUTHORITY_FIELDS}
        actor = restore_initiating_authority(db, workspace_id=preview.workspace_id, fields=fields)
        assert_live_workspace_authority(db, actor, "scientist")
        require_capability_enabled("responses")
        request = ResponsePreviewRequest.model_validate(preview.request)
        if request_digest(request) != preview.request_digest:
            raise AttemptRefused("preview_context_changed")
        plan = active_plan(db)
        if plan is None or plan.registration.id != preview.plan_registration_id:
            raise AttemptRefused("preview_plan_changed")
        catalogue_plan = registered_plan(plan.registration)
        registration_id = plan.registration.id
        study = _study(db, claim)
        spec_digest = preview.spec_digest
        db.rollback()
    return actor, request, catalogue_plan, registration_id, study, spec_digest


def run_preview(
    claim: PreviewClaim,
    *,
    database_url: str,
    storage_root: Path,
    stop: threading.Event,
) -> PreviewChildSuccess | PreviewChildFailure:
    """Evaluate the admitted specification and return the detached preview or a refusal."""
    remaining = (claim.deadline_at - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        return PreviewChildFailure(code="preview_deadline_exceeded")
    control = control_engine(database_url, f"fermplot-preview-control:{claim.preview_id}")
    science = control_engine(database_url, f"fermplot-preview:{claim.preview_id}")
    deadline = monotonic() + remaining
    guard = PreviewGuard(control, claim, stop=stop, deadline_monotonic=deadline)
    try:
        resolved = _resolve_preview(control, claim)
        actor, request, catalogue_plan, registration_id, study, spec_digest = resolved
        guard.check_active()
        context, sources = prepare_scalar_preview(
            science,
            actor,
            request.run_id,
            request.spec,
            guard,
            catalogue_plan=catalogue_plan,
            storage_root=storage_root,
            deadline_monotonic=deadline,
        )
        guard.check_active()
        preview = ResponsePreview(
            study=study,
            spec_digest=spec_digest,
            plan_registration_id=registration_id,
            input_digest=_input_digest(context.selected_count, sources),
            context_digest=_context_digest(context),
            snapshot=context,
            sources=sources,
        )
        return PreviewChildSuccess(preview=preview)
    except AttemptRefused as exc:
        return PreviewChildFailure(code=exc.code)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return PreviewChildFailure(
            code=(
                "preview_capability_disabled"
                if detail.get("code") == "capability_unavailable"
                else "preview_authority_revoked"
            )
        )
    except CatalogueEpochChanged:
        return PreviewChildFailure(code="preview_plan_changed")
    except RetainedStorageError as exc:
        code = storage_refusal_code(exc)
        if code == "preview_internal_error":
            logger.warning("Preview %s refused by retained storage: %s", claim.preview_id, exc)
        return PreviewChildFailure(code=code)
    except TransactionBudgetExceeded:
        return PreviewChildFailure(code="preview_deadline_exceeded")
    except DBAPIError as exc:
        if is_bounded_wait_error(exc):
            return PreviewChildFailure(code="preview_busy")
        logger.exception("Preview %s failed in the database", claim.preview_id)
        return PreviewChildFailure(code="preview_internal_error")
    except Exception:
        logger.exception("Preview %s failed", claim.preview_id)
        return PreviewChildFailure(code="preview_internal_error")
    finally:
        science.dispose()
        control.dispose()


def _input_digest(selected_count: int, sources) -> str:
    return _digest(
        canonical_retained_bytes(
            {
                "selected_count": selected_count,
                "sources": [item.model_dump(mode="json") for item in sources],
            }
        )
    )


def _context_digest(context) -> str:
    return _digest(canonical_retained_bytes(context))


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _read_bounded_line(stream, limit: int) -> str | None:
    chunks, size = [], 0
    while True:
        character = stream.read(1)
        if character == "":
            return None
        if character == "\n":
            return "".join(chunks)
        size += 1
        if size > limit:
            return None
        chunks.append(character)


def main(run: Callable[..., PreviewChildSuccess | PreviewChildFailure] = run_preview) -> int:
    """Handshake with the preview supervisor, evaluate after GO and report one outcome line.

    ``run`` receives the claim and keyword arguments ``database_url``, ``storage_root``
    and ``stop``; the containment suite substitutes scripted work while keeping this exact
    handshake, address-space cap and timer.
    """
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    line = _read_bounded_line(sys.stdin, MAX_DESCRIPTOR_BYTES)
    if line is None:
        return EXIT_BEFORE_GO
    try:
        descriptor = PreviewDescriptor.model_validate_json(line)
    except ValidationError:
        return EXIT_BEFORE_GO
    claim = descriptor.claim
    remaining = (claim.deadline_at - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        return EXIT_BEFORE_GO
    # The cap is applied here, not in the work itself, so a scripted child cannot run
    # without it. RLIMIT_AS also has to precede the imports the work will pull in.
    resource.setrlimit(
        resource.RLIMIT_AS, (descriptor.address_space_bytes, descriptor.address_space_bytes)
    )
    # setitimer, not alarm: alarm rounds up to a whole second and would let the child
    # outlive its deadline. SIGALRM keeps its default disposition, so this ends the
    # process even when both control processes are gone; nothing rearms it.
    signal.setitimer(signal.ITIMER_REAL, remaining)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    sys.stdout.write(
        PreviewChildIdentity(
            pid=os.getpid(), start_ticks=process_start_ticks(os.getpid())
        ).model_dump_json()
        + "\n"
    )
    sys.stdout.flush()
    if _read_bounded_line(sys.stdin, 8) != "GO":
        return EXIT_BEFORE_GO
    report = run(
        claim,
        database_url=os.environ["DATABASE_URL"],
        storage_root=Path(descriptor.storage_root),
        stop=stop,
    )
    sys.stdout.write(report.model_dump_json() + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
