"""Workspace-wide ZIP archive export endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.admission import demo_preparation
from app.api.bundle_response import PreparedBundleResponse, register_prepared_bundle
from app.api.refusals import TEXT, coded_refusal, refusal_responses
from app.auth import active_workspace, require_workspace_viewer
from app.core.rate_limit import EXPORT_LIMIT, limiter
from app.db.database import ScientificReadUnavailable, get_db, scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.roles import role_at_least
from app.kernel.wire import NO_STORE
from app.models.domain import DelegatedScope, TargetType
from app.portable.fermplot.workspace_bundle_models import (
    RUN_BUNDLE_FORMAT_VERSION,
    WORKSPACE_BUNDLE_FORMAT,
    WORKSPACE_BUNDLE_FORMAT_VERSION,
)
from app.schemas.auth import Principal
from app.services.export_audit import record_export_audit
from app.services.run_export import BundleTooLarge, SourceChecksumMismatch
from app.services.superseded_snapshots import SupersededSnapshotError
from app.services.workspace_export import (
    WORKSPACE_BUNDLE_PREPARATION_SECONDS,
    PreparedWorkspaceBundle,
    prepare_workspace_bundle,
)

router = APIRouter()

WORKSPACE_EXPORT_TOO_LARGE_MESSAGE = (
    "Workspace export exceeded the 256 MiB uncompressed size limit. "
    "Export individual runs or use pg_dump for larger workspaces."
)
WORKSPACE_EXPORT_UNAVAILABLE_MESSAGE = (
    "Workspace export exceeded the 30 s preparation budget or the read snapshot was "
    "unavailable. Retry shortly, export individual runs, or use pg_dump."
)
SOURCE_CHECKSUM_MISMATCH_MESSAGE = (
    "A retained source file failed SHA-256 verification during workspace export."
)
SUPERSEDED_SNAPSHOT_MISMATCH_MESSAGE = (
    "A superseded generation snapshot is missing or failed SHA-256 verification."
)


def require_workspace_export_access(
    actor: Principal = Depends(require_workspace_viewer),
) -> Principal:
    """Admit workspace admins or delegated credentials carrying ``export:read``.

    Human sessions and non-delegated principals always require workspace ``admin``.
    Delegated credentials stay inside the ``scientist`` role ceiling and are admitted
    only for scientific-only export when carrying ``export:read`` in ``workspace`` mode.
    """
    grant = actor.delegated
    if grant is not None:
        if DelegatedScope.EXPORT_READ.value not in grant.scopes:
            raise Refusal(RefusalKind.FORBIDDEN, "delegated_scope_denied", headers=NO_STORE)
        if grant.resource_mode != "workspace":
            raise Refusal(RefusalKind.FORBIDDEN, "delegated_resource_denied", headers=NO_STORE)
        return actor
    if not role_at_least(active_workspace(actor).role, "admin"):
        raise Refusal(RefusalKind.FORBIDDEN, "workspace_permission_denied")
    return actor


@router.get(
    "/workspace-export",
    response_class=FileResponse,
    responses={
        **refusal_responses(
            413,
            "The workspace export exceeded its byte budget",
            coded_refusal("workspace_export_too_large", message=TEXT),
        ),
        **refusal_responses(
            503,
            "The workspace export could not be prepared",
            coded_refusal("source_checksum_mismatch", message=TEXT),
            coded_refusal("superseded_snapshot_checksum_mismatch", message=TEXT),
            coded_refusal("scientific_read_unavailable", message=TEXT),
        ),
    },
    dependencies=[Depends(require_workspace_export_access), Depends(demo_preparation)],
)
@limiter.limit(EXPORT_LIMIT)
def export_workspace_bundle(
    request: Request,
    include_superseded_snapshots: bool = Query(
        False,
        description="Include verified superseded generation .jsonl.gz snapshots in the archive.",
    ),
    actor: Principal = Depends(require_workspace_export_access),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Prepare a bounded workspace export ZIP in one snapshot, then record an audit event."""
    workspace = active_workspace(actor)
    is_delegated = actor.delegated is not None
    if is_delegated and include_superseded_snapshots:
        raise Refusal(RefusalKind.FORBIDDEN, "workspace_permission_denied", headers=NO_STORE)
    prepared: PreparedWorkspaceBundle | None = None
    try:
        bind = db.get_bind()
        db.close()
        with scientific_read_session(
            bind,
            operation="workspace_export",
            timeout_ms=WORKSPACE_BUNDLE_PREPARATION_SECONDS * 1000,
        ) as snapshot:
            if is_delegated:
                prepared = prepare_workspace_bundle(snapshot, actor, include_audit=False)
            elif include_superseded_snapshots:
                prepared = prepare_workspace_bundle(
                    snapshot, actor, include_superseded_snapshots=True
                )
            else:
                prepared = prepare_workspace_bundle(snapshot, actor)
            register_prepared_bundle(request, prepared.path)
        record_export_audit(
            bind,
            request=request,
            actor=actor,
            target_type=TargetType.WORKSPACE,
            target_id=str(workspace.id),
            workspace_id=workspace.id,
            parameters={
                "bundle_format": WORKSPACE_BUNDLE_FORMAT,
                "bundle_format_version": WORKSPACE_BUNDLE_FORMAT_VERSION,
                "run_bundle_format_version": RUN_BUNDLE_FORMAT_VERSION,
                "export_scope": prepared.export_scope,
                "include_superseded_snapshots": include_superseded_snapshots,
                "counts": prepared.counts.model_dump(mode="json"),
                "filename": prepared.filename,
            },
        )
    except BundleTooLarge as exc:
        if prepared is not None:
            prepared.path.unlink(missing_ok=True)
        raise Refusal(
            RefusalKind.TOO_LARGE,
            "workspace_export_too_large",
            message=WORKSPACE_EXPORT_TOO_LARGE_MESSAGE,
            headers=NO_STORE,
        ) from exc
    except SourceChecksumMismatch as exc:
        if prepared is not None:
            prepared.path.unlink(missing_ok=True)
        raise Refusal(
            RefusalKind.UNAVAILABLE,
            "source_checksum_mismatch",
            message=SOURCE_CHECKSUM_MISMATCH_MESSAGE,
            headers=NO_STORE,
        ) from exc
    except SupersededSnapshotError as exc:
        if prepared is not None:
            prepared.path.unlink(missing_ok=True)
        raise Refusal(
            RefusalKind.UNAVAILABLE,
            "superseded_snapshot_checksum_mismatch",
            message=SUPERSEDED_SNAPSHOT_MISMATCH_MESSAGE,
            headers=NO_STORE,
        ) from exc
    except ScientificReadUnavailable as exc:
        if prepared is not None:
            prepared.path.unlink(missing_ok=True)
        raise Refusal(
            RefusalKind.UNAVAILABLE,
            "scientific_read_unavailable",
            message=WORKSPACE_EXPORT_UNAVAILABLE_MESSAGE,
            headers={**NO_STORE, "Retry-After": "1"},
        ) from exc
    except BaseException:
        if prepared is not None:
            prepared.path.unlink(missing_ok=True)
        raise

    return PreparedBundleResponse(
        prepared.path,
        media_type="application/zip",
        filename=prepared.filename,
        headers=NO_STORE,
    )
