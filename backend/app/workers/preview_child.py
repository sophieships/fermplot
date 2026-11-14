"""Evaluate one unsaved response specification on a worker thread.

The evaluation rereads the ephemeral control row, restores and rechecks the initiating
authority, and runs the same streaming evaluator core the durable path uses. It writes
no domain row of any kind and returns a detached preview, or a closed refusal that
carries no payload.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import Engine, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT_FINITE, canonical_digest
from app.core.authorization import assert_live_workspace_authority
from app.core.capabilities import require_capability_enabled
from app.db.transaction_budget import TransactionBudgetExceeded
from app.models.domain import Experiment, ScientificPreviewAttempt
from app.schemas.response_input_discovery import ResponseInputStudy
from app.schemas.response_preview import (
    PreviewChildFailure,
    PreviewChildSuccess,
    PreviewClaim,
    ResponsePreview,
    ResponsePreviewRequest,
)
from app.kernel.database_waits import is_bounded_wait_error
from app.services.initiating_authority import (
    INITIATING_AUTHORITY_FIELDS,
    restore_initiating_authority,
)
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
from app.workers.response_control import (
    AttemptRefused,
    control_engine,
)

logger = logging.getLogger(__name__)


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
        fields = {name: getattr(preview, name) for name in INITIATING_AUTHORITY_FIELDS}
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
    deadline_monotonic: float,
) -> PreviewChildSuccess | PreviewChildFailure:
    """Evaluate the admitted specification and return the detached preview or a refusal."""
    if monotonic() >= deadline_monotonic:
        return PreviewChildFailure(code="preview_deadline_exceeded")
    control = control_engine(database_url, f"fermplot-preview-control:{claim.preview_id}")
    science = control_engine(database_url, f"fermplot-preview:{claim.preview_id}")
    guard = PreviewGuard(control, claim, stop=stop, deadline_monotonic=deadline_monotonic)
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
            deadline_monotonic=deadline_monotonic,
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
    return canonical_digest(
        {
            "selected_count": selected_count,
            "sources": [item.model_dump(mode="json") for item in sources],
        },
        ASCII_COMPACT_FINITE,
    )


def _context_digest(context) -> str:
    return canonical_digest(context.model_dump(mode="json"), ASCII_COMPACT_FINITE)
