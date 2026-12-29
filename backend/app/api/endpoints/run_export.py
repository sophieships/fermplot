"""Endpoint for bounded run export bundle downloads."""

from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.types import Receive, Scope, Send

from app.api.admission import demo_preparation
from app.auth import active_workspace, parse_id_or_not_found, require_workspace_viewer
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import ScientificReadUnavailable, get_db, scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.roles import role_at_least
from app.kernel.wire import NO_STORE
from app.models.domain import TargetType
from app.schemas.auth import Principal
from app.services.export_audit import record_export_audit
from app.services.run_commands import visible_run
from app.services.run_export import (
    BUNDLE_COMPONENTS,
    DEFAULT_COMPONENTS,
    BundleTooLarge,
    SourceChecksumMismatch,
    bundle_filename,
    parse_bundle_components,
    prepare_run_bundle,
)

router = APIRouter()


class _PreparedBundleResponse(FileResponse):
    """Release a private artifact even when delivery is cancelled before the first byte."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope = {
            **scope,
            "extensions": {
                key: value
                for key, value in scope.get("extensions", {}).items()
                if key != "http.response.pathsend"
            },
        }
        try:
            await super().__call__(scope, receive, send)
        finally:
            Path(self.path).unlink(missing_ok=True)  # noqa: ASYNC240 - one local unlink


@router.get(
    "/runs/{run_id}/export",
    response_class=FileResponse,
    dependencies=[Depends(require_workspace_viewer), Depends(demo_preparation)],
)
@limiter.limit(DATA_LIMIT)
def export_run_bundle(
    request: Request,
    run_id: str,
    include: str = Query(
        DEFAULT_COMPONENTS,
        description=f"Comma-separated bundle components: {', '.join(BUNDLE_COMPONENTS)}.",
    ),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Prepare a bounded run bundle in one snapshot, then release the database before delivery."""
    try:
        components = parse_bundle_components(include)
    except ValueError as exc:
        raise Refusal(RefusalKind.INVALID, "invalid_export_components", message=str(exc)) from exc
    path = None
    try:
        bind = db.get_bind()
        db.close()
        with scientific_read_session(bind) as snapshot:
            run = visible_run(snapshot, active_workspace(actor).id, parse_id_or_not_found(run_id))
            exported_run_id = run.id
            workspace_id = run.workspace_id
            filename = bundle_filename(run)
            path = prepare_run_bundle(snapshot, actor, run, components)
        workspace = active_workspace(actor)
        delivered_components = sorted(
            component
            for component in components
            if component != "audit" or role_at_least(workspace.role, "admin")
        )
        record_export_audit(
            bind,
            request=request,
            actor=actor,
            target_type=TargetType.RUN,
            target_id=str(exported_run_id),
            workspace_id=workspace_id,
            parameters={
                "components": delivered_components,
                "requested_components": sorted(components),
                "filename": filename,
            },
        )
    except (BundleTooLarge, ScientificReadUnavailable, SourceChecksumMismatch) as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        code = (
            "run_export_too_large"
            if isinstance(exc, BundleTooLarge)
            else "source_checksum_mismatch"
            if isinstance(exc, SourceChecksumMismatch)
            else "scientific_read_unavailable"
        )
        raise Refusal(
            RefusalKind.TOO_LARGE if isinstance(exc, BundleTooLarge) else RefusalKind.UNAVAILABLE,
            code,
            headers={
                **NO_STORE,
                **({"Retry-After": "1"} if isinstance(exc, ScientificReadUnavailable) else {}),
            },
        ) from exc
    except BaseException:
        if path is not None:
            path.unlink(missing_ok=True)
        raise
    return _PreparedBundleResponse(
        path,
        media_type="application/zip",
        filename=filename,
        headers=NO_STORE,
    )
