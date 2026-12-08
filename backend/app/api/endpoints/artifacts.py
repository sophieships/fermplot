"""Immutable artifact discovery, reads, previews and versioned commands."""

from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, Response
from pydantic import TypeAdapter
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, admitted_preparation
from app.api.command_routes import (
    no_store_route,
    run_prepared_command,
    run_scoped_command,
    versioned_command_response,
)
from app.core.artifact_vocabulary import ArtifactKindName, DataState
from app.core.auth import require_auth
from app.core.authorization import (
    active_workspace,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.core.commands import (
    assert_record_revision,
    optional_idempotency_key,
    require_idempotency_key,
)
from app.core.delegated_credentials import assert_inline_preparation
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.kernel.wire import NO_STORE, versioned_etag
from app.models.domain import Artifact, ArtifactVersion
from app.schemas.artifacts import (
    ARTIFACT_PAGE_MAX,
    ArtifactCreate,
    ArtifactDetail,
    ArtifactKindRead,
    ArtifactKindsRead,
    ArtifactMaterializationRead,
    ArtifactPage,
    ArtifactPreviewRead,
    ArtifactPreviewRequest,
    ArtifactReceiptRead,
    ArtifactRefresh,
    ArtifactResultRead,
    ArtifactSpec,
    ArtifactVersionCreate,
    ArtifactVersionPage,
    TimeseriesSpec,
)
from app.schemas.auth import Principal
from app.services import artifacts as service
from app.services.artifact_catalogue import kind_catalogue, supports_async_preparation
from app.services.artifact_requests import enqueue_request
from app.services.command_receipts import (
    CommandContext,
    CommandOutcome,
    CommandRequest,
)

_SPECS = TypeAdapter(ArtifactSpec)


def _definition_spec(spec: ArtifactSpec) -> ArtifactSpec:
    if isinstance(spec, TimeseriesSpec) and spec.compare_capture is not None:
        return spec.model_copy(update={"compare_capture": None})
    return spec


router = APIRouter(route_class=no_store_route("invalid_artifact_request"))


def _receipt(
    response: Response, outcome: CommandOutcome, *, location: str | None = None
) -> ArtifactReceiptRead:
    return versioned_command_response(
        response, outcome, ArtifactReceiptRead, ArtifactResultRead, location=location
    )


def _assert_preparation_admitted(actor: Principal, spec: ArtifactSpec, preparation: str) -> None:
    """Refuse a durable request this kind or this credential cannot carry to publication.

    Raises:
        HTTPException: The kind prepares inline only (409), or the caller holds a
            delegated credential a queued command cannot re-read at publication (403).
    """
    if preparation == "async" and not supports_async_preparation(spec.kind):
        raise HTTPException(
            409, detail={"code": "artifact_async_preparation_unsupported"}, headers=NO_STORE
        )
    assert_inline_preparation(actor, preparation)


@router.get(
    "/artifact-kinds",
    response_model=ArtifactKindsRead,
    operation_id="list_artifact_kinds",
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_artifact_kinds(request: Request) -> ArtifactKindsRead:
    """Describe the immutable code-owned artifact kinds this build implements."""
    return ArtifactKindsRead(kinds=[ArtifactKindRead(**entry) for entry in kind_catalogue()])


@router.post(
    "/artifacts/preview",
    response_model=ArtifactPreviewRead,
    operation_id="preview_artifact",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def post_artifact_preview(
    request: Request,
    body: ArtifactPreviewRequest = Body(),
    actor: Principal = Depends(require_workspace_viewer),
    slot: PreparationSlot = Depends(admitted_preparation),
    db: Session = Depends(get_db),
) -> ArtifactPreviewRead:
    """Prepare bounded ephemeral evidence for an unsaved definition, writing no domain row."""
    capture = body.spec.compare_capture if isinstance(body.spec, TimeseriesSpec) else None
    db.close()  # Authorization leaves a transaction open on the request session.
    prepared = service.prepare(actor, _definition_spec(body.spec), expected_capture=capture)
    slot.release()
    return ArtifactPreviewRead(
        kind=prepared.kind,
        definition_hash=prepared.definition_hash,
        input_vector_hash=prepared.input_vector_hash,
        payload=prepared.payload,
        payload_bytes=prepared.payload_bytes,
        warnings=prepared.warnings,
        renderer_profile=prepared.renderer_profile,
        renderer_build=prepared.renderer_build,
        captured_at=prepared.captured_at,
    )


@router.get(
    "/artifacts",
    response_model=ArtifactPage,
    operation_id="list_artifacts",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_artifacts(
    request: Request,
    limit: int = Query(25, ge=1, le=ARTIFACT_PAGE_MAX),
    cursor: str | None = Query(None, max_length=512),
    state: str | None = Query(None, pattern="^(active|archived)$"),
    kind: ArtifactKindName | None = Query(None),
    freshness: DataState | None = Query(None),
    search: str | None = Query(
        None, min_length=1, max_length=255, description="Case-insensitive literal title substring."
    ),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ArtifactPage:
    """List this workspace's artifacts newest first behind a stable scoped cursor.

    ``state``, ``kind`` and ``search`` narrow the query itself. ``freshness`` evaluates the
    computed data state for a bounded number of artifacts per request and returns the
    cursor to continue from. A cursor belongs to the exact selection that minted it.
    """
    return service.read_artifacts(
        db,
        actor,
        limit=limit,
        cursor=cursor,
        state=state,
        kind=kind,
        data_state=freshness,
        search=search,
    )


@router.post(
    "/artifacts",
    response_model=ArtifactReceiptRead,
    operation_id="create_artifact",
    status_code=201,
    responses={202: {"description": "Queued for preparation", "model": ArtifactReceiptRead}},
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def post_artifact(
    request: Request,
    response: Response,
    body: ArtifactCreate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
    slot: PreparationSlot = Depends(admitted_preparation),
) -> ArtifactReceiptRead:
    """Create a draft artifact, its first definition and its first saved evidence."""
    capture = body.spec.compare_capture if isinstance(body.spec, TimeseriesSpec) else None
    spec = _definition_spec(body.spec)
    # Queueing requires an immutable head definition before the worker can check the capture.
    preparation = "inline" if capture is not None else body.preparation
    _assert_preparation_admitted(actor, spec, preparation)
    command = CommandRequest(
        operation="artifacts.create",
        idempotency_key=idempotency_key,
        path={},
        body=body.model_dump(mode="json"),
    )
    if preparation == "async":
        slot.release()
        outcome = run_scoped_command(
            request,
            db,
            actor,
            command,
            handler=lambda context: enqueue_request(db, context, spec=spec, artifact=None),
            check_visibility=lambda: None,
            capability="artifacts",
            minimum_role="technician",
        )
        return _receipt(response, outcome)
    outcome = run_prepared_command(
        request,
        db,
        actor,
        command,
        slot,
        prepare=lambda: service.prepare(actor, spec, expected_capture=capture),
        handler=lambda context, prepared: service.create_artifact(
            db, context, spec, prepared, pinned_compare=capture is not None
        ),
        check_visibility=lambda: None,
        capability="artifacts",
        minimum_role="technician",
    )
    return _receipt(response, outcome, location=f"/api/artifacts/{outcome.receipt.result_id}")


@router.get(
    "/artifacts/{artifact_id}",
    response_model=ArtifactDetail,
    operation_id="get_artifact",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_artifact(
    request: Request,
    response: Response,
    artifact_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ArtifactDetail:
    """Read one artifact with its head definition and head evidence resolved."""
    detail = service.read_artifact(db, actor, artifact_id)
    response.headers["ETag"] = versioned_etag(
        "artifact", detail.artifact.id, detail.artifact.record_revision
    )
    return detail


@router.get(
    "/artifacts/{artifact_id}/versions",
    response_model=ArtifactVersionPage,
    operation_id="list_artifact_versions",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_artifact_versions(
    request: Request,
    artifact_id: UUID,
    limit: int = Query(25, ge=1, le=ARTIFACT_PAGE_MAX),
    cursor: str | None = Query(None, max_length=512),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ArtifactVersionPage:
    """List one artifact's immutable definitions newest first."""
    return service.read_versions(db, actor, artifact_id, limit=limit, cursor=cursor)


def _editable(
    db: Session, workspace_id: UUID, artifact_id: UUID, *, lock: bool = False
) -> Artifact:
    """Resolve a visible artifact and refuse one that has been archived.

    This read opens the request session's transaction, so a caller that goes on to
    prepare must close it with ``db.rollback()`` first: the preparation snapshot and the
    command transaction never overlap.

    Raises:
        HTTPException: The artifact is hidden or absent (404), or archived (409).
    """
    artifact = service.visible_artifact(db, workspace_id, artifact_id, lock=lock)
    if artifact.state == "archived":
        raise HTTPException(409, detail={"code": "artifact_archived"})
    return artifact


def _commanded(
    db: Session,
    context: CommandContext,
    artifact_id: UUID,
    precondition: str | None,
    *,
    require_active: bool = True,
) -> Artifact:
    """Resolve the artifact inside the handler and assert its exact current revision.

    The row is taken exclusively before its revision is read, so two commands carrying
    the same precondition are ordered: the loser reads the revision the winner published
    and is refused with `412`. The precondition is asserted here rather than before the
    command, so a replay of a committed command — which arrives with the ``If-Match``
    the caller originally sent, stale by then — returns the committed receipt instead of
    a 412. Archiving is the one command that may name an already archived artifact,
    which its own handler refuses with ``artifact_already_archived``.
    """
    artifact = (
        _editable(db, context.workspace_id, artifact_id, lock=True)
        if require_active
        else service.visible_artifact(db, context.workspace_id, artifact_id, lock=True)
    )
    assert_record_revision("artifact", artifact.id, artifact.record_revision, precondition)
    return artifact


@router.post(
    "/artifacts/{artifact_id}/versions",
    response_model=ArtifactReceiptRead,
    operation_id="create_artifact_version",
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def post_artifact_version(
    request: Request,
    response: Response,
    artifact_id: UUID,
    body: ArtifactVersionCreate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    slot: PreparationSlot = Depends(admitted_preparation),
) -> ArtifactReceiptRead:
    """Publish a new definition; every earlier payload, hash and pin stays exactly as it was."""
    spec = _definition_spec(body.spec)
    _assert_preparation_admitted(actor, spec, body.preparation)
    artifact = _editable(db, active_workspace(actor).id, artifact_id)
    if artifact.kind != spec.kind:
        raise HTTPException(409, detail={"code": "artifact_kind_mismatch"})
    command = CommandRequest(
        operation="artifacts.version",
        idempotency_key=idempotency_key,
        path={"artifact_id": str(artifact_id)},
        body=body.model_dump(mode="json"),
        precondition=if_match,
    )

    def check_visibility() -> None:
        _editable(db, active_workspace(actor).id, artifact_id)

    if body.preparation == "async":
        slot.release()
        outcome = run_scoped_command(
            request,
            db,
            actor,
            command,
            handler=lambda context: enqueue_request(
                db,
                context,
                spec=spec,
                artifact=_commanded(db, context, artifact_id, if_match),
            ),
            check_visibility=check_visibility,
            capability="artifacts",
            minimum_role="technician",
        )
        return _receipt(response, outcome)
    outcome = run_prepared_command(
        request,
        db,
        actor,
        command,
        slot,
        prepare=lambda: service.prepare(actor, spec),
        handler=lambda context, prepared: service.add_version(
            db, context, _commanded(db, context, artifact_id, if_match), spec, prepared
        ),
        check_visibility=check_visibility,
        capability="artifacts",
        minimum_role="technician",
    )
    return _receipt(response, outcome)


@router.post(
    "/artifacts/{artifact_id}/refresh",
    response_model=ArtifactReceiptRead,
    operation_id="refresh_artifact",
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def post_artifact_refresh(
    request: Request,
    response: Response,
    artifact_id: UUID,
    body: ArtifactRefresh,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    slot: PreparationSlot = Depends(admitted_preparation),
) -> ArtifactReceiptRead:
    """Re-materialize the head definition against current inputs, or refuse the whole command."""
    artifact = _editable(db, active_workspace(actor).id, artifact_id)
    if artifact.head_version_id is None:
        raise HTTPException(409, detail={"code": "artifact_has_no_definition"})
    version = db.get_one(ArtifactVersion, artifact.head_version_id)
    spec = _spec_of(version)
    _assert_preparation_admitted(actor, spec, body.preparation)
    command = CommandRequest(
        operation="artifacts.refresh",
        idempotency_key=idempotency_key,
        path={"artifact_id": str(artifact_id)},
        body=body.model_dump(mode="json"),
        precondition=if_match,
    )

    def check_visibility() -> None:
        _editable(db, active_workspace(actor).id, artifact_id)

    if body.preparation == "async":
        slot.release()
        outcome = run_scoped_command(
            request,
            db,
            actor,
            command,
            handler=lambda context: enqueue_request(
                db,
                context,
                spec=spec,
                artifact=_commanded(db, context, artifact_id, if_match),
                version=version,
            ),
            check_visibility=check_visibility,
            capability="artifacts",
            minimum_role="technician",
        )
        return _receipt(response, outcome)
    outcome = run_prepared_command(
        request,
        db,
        actor,
        command,
        slot,
        prepare=lambda: service.prepare(actor, spec),
        handler=lambda context, prepared: service.refresh_artifact(
            db,
            context,
            _commanded(db, context, artifact_id, if_match),
            version,
            prepared,
        ),
        check_visibility=check_visibility,
        capability="artifacts",
        minimum_role="technician",
    )
    return _receipt(response, outcome)


def _spec_of(version: ArtifactVersion) -> ArtifactSpec:
    """Reconstruct the definition a refresh must re-materialize."""
    return _SPECS.validate_python(version.spec)


@router.post(
    "/artifacts/{artifact_id}/archive",
    response_model=ArtifactReceiptRead,
    operation_id="archive_artifact",
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def post_artifact_archive(
    request: Request,
    response: Response,
    artifact_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Depends(optional_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
) -> ArtifactReceiptRead:
    """Archive the identity; every version, payload and pin is preserved unchanged."""
    command = CommandRequest(
        operation="artifacts.archive",
        idempotency_key=idempotency_key,
        path={"artifact_id": str(artifact_id)},
        body={},
        precondition=if_match,
    )

    def check_visibility() -> None:
        service.visible_artifact(db, active_workspace(actor).id, artifact_id)

    outcome = run_scoped_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: service.archive_artifact(
            db, context, _commanded(db, context, artifact_id, if_match, require_active=False)
        ),
        check_visibility=check_visibility,
        capability="artifacts",
        minimum_role="technician",
    )
    return _receipt(response, outcome)


@router.get(
    "/artifact-materializations/{materialization_id}",
    response_model=ArtifactMaterializationRead,
    operation_id="get_artifact_materialization",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_artifact_materialization(
    request: Request,
    materialization_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ArtifactMaterializationRead:
    """Read exact saved evidence after its complete owning chain is authorized."""
    return service.read_materialization(db, actor, materialization_id)
