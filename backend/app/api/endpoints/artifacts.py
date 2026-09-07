"""Immutable artifact discovery, reads, previews and versioned commands."""

from contextlib import contextmanager
from collections.abc import Callable, Iterator
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import TypeAdapter
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.authorization import (
    active_workspace,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.api.admission import PreparationSlot, admitted_preparation
from app.core.commands import (
    COMMAND_CACHE_CONTROL,
    require_idempotency_key,
    versioned_etag,
)
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import ScientificReadUnavailable, get_db
from app.models.domain import Artifact, ArtifactVersion
from app.schemas.artifacts import (
    ArtifactCreate,
    ArtifactKindName,
    ArtifactSpec,
    ArtifactDetail,
    ArtifactKindRead,
    ArtifactKindsRead,
    ArtifactMaterializationRead,
    ArtifactPage,
    ArtifactPreviewRead,
    ArtifactPreviewRequest,
    ArtifactReceiptRead,
    ArtifactRefresh,
    ArtifactRequestPage,
    ArtifactRequestRead,
    ArtifactVersionCreate,
    ArtifactVersionPage,
    ArtifactResultRead,
    ARTIFACT_PAGE_MAX,
    DataState,
)
from app.schemas.auth import Principal
from app.services import artifacts as service
from app.services.artifact_kinds import kind_catalogue, supports_async_preparation
from app.services.artifact_requests import (
    cancel_request,
    enqueue_request,
    read_request,
    read_requests,
)
from app.services.audit_context import AuditContext
from app.services.scientific_queries import QueryRefused
from app.services.command_receipts import (
    CommandBusyError,
    CommandContext,
    CommandRequest,
    CommandResult,
    IdempotencyKeyMismatchError,
    PreconditionFailedError,
    PreconditionRequiredError,
    execute_command,
)

NO_STORE = {"Cache-Control": "private, no-store"}
_SPECS = TypeAdapter(ArtifactSpec)


class ArtifactRoute(APIRoute):
    """Keep every artifact response private and unstored, including its refusals."""

    def get_route_handler(self):
        """Apply no-store to results and to every error this router raises.

        Preparation reads through the same bounded scientific services the typed queries
        do and refuses in the same two ways, so the refusals are rendered exactly as
        ``QueryRoute`` renders them rather than escaping as an unhandled ``500``.
        """
        handler = super().get_route_handler()

        async def no_store(request: Request):
            try:
                response = await handler(request)
            except RequestValidationError as exc:
                raise HTTPException(
                    422, detail={"code": "invalid_artifact_request"}, headers=NO_STORE
                ) from exc
            except QueryRefused as exc:
                raise exc.as_http() from exc
            except ScientificReadUnavailable as exc:
                raise HTTPException(
                    503,
                    detail={"code": "scientific_read_unavailable"},
                    headers={**NO_STORE, "Retry-After": "1"},
                ) from exc
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), **NO_STORE}
                raise
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return no_store


router = APIRouter(route_class=ArtifactRoute)


@contextmanager
def _command_errors() -> Iterator[None]:
    """Translate typed command outcomes into their stable HTTP responses."""
    try:
        yield
    except service.InputsChanged as exc:
        raise HTTPException(
            409, detail={"code": "inputs_changed"}, headers={"Retry-After": "1"}
        ) from exc
    except CommandBusyError as exc:
        raise HTTPException(
            409, detail={"code": "command_busy"}, headers={"Retry-After": "1"}
        ) from exc
    except IdempotencyKeyMismatchError as exc:
        raise HTTPException(409, detail={"code": "idempotency_key_mismatch"}) from exc
    except PreconditionRequiredError as exc:
        raise HTTPException(428, detail={"code": "precondition_required"}) from exc
    except PreconditionFailedError as exc:
        raise HTTPException(
            412,
            detail={
                "code": "precondition_failed",
                "current_record_revision": str(exc.current_record_revision),
                "etag": exc.etag,
            },
        ) from exc


def _assert_preparation_supported(spec: ArtifactSpec, preparation: str) -> None:
    """Refuse a durable request for a kind the catalogue says prepares inline only.

    Raises:
        HTTPException: The kind does not support asynchronous preparation (409).
    """
    if preparation == "async" and not supports_async_preparation(spec.kind):
        raise HTTPException(
            409, detail={"code": "artifact_async_preparation_unsupported"}, headers=NO_STORE
        )


def _artifact_etag(artifact: Artifact) -> str:
    return versioned_etag("artifact", artifact.id, artifact.record_revision)


def assert_artifact_revision(artifact: Artifact, precondition: str | None) -> None:
    """Require the exact current artifact revision before applying a command.

    Raises:
        PreconditionRequiredError: ``If-Match`` was absent.
        PreconditionFailedError: ``If-Match`` did not name the current revision.
    """
    etag = _artifact_etag(artifact)
    if precondition is None:
        raise PreconditionRequiredError()
    if precondition != etag:
        raise PreconditionFailedError(
            current_record_revision=artifact.record_revision, etag=etag
        )


def _receipt(
    response: Response, outcome, *, location: str | None = None
) -> ArtifactReceiptRead:
    receipt = outcome.receipt
    response.status_code = receipt.status_code
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    response.headers["Command-Receipt-ID"] = str(receipt.id)
    response.headers["ETag"] = versioned_etag(
        receipt.result_kind, receipt.result_id, receipt.result_record_revision
    )
    if outcome.replayed:
        response.headers["Command-Replayed"] = "true"
    if location is not None:
        response.headers["Location"] = location
    return ArtifactReceiptRead(
        receipt_id=receipt.id,
        operation=receipt.operation,
        idempotency_key=receipt.idempotency_key,
        status_code=receipt.status_code,
        committed_at=receipt.committed_at,
        result=ArtifactResultRead(
            kind=receipt.result_kind,
            id=receipt.result_id,
            record_revision=str(receipt.result_record_revision),
        ),
    )


def _run_command(
    request: Request,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    *,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], None],
):
    with _command_errors():
        return execute_command(
            db,
            capability="artifacts",
            actor=actor,
            audit=AuditContext.from_request(request, actor),
            minimum_role="technician",
            request=command,
            check_visibility=check_visibility,
            handler=handler,
        )


@router.get(
    "/artifact-kinds",
    response_model=ArtifactKindsRead,
    operation_id="list_artifact_kinds",
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_artifact_kinds(request: Request):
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
):
    """Prepare bounded ephemeral evidence for an unsaved definition, writing no domain row."""
    prepared = service.prepare(actor, body.spec)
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
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List this workspace's artifacts newest first behind a stable scoped cursor.

    ``state`` and ``kind`` narrow the query itself. ``freshness`` narrows on the computed
    data state, so it examines a bounded number of artifacts per request and answers with
    the cursor to continue from. A cursor belongs to the exact selection that minted it.
    """
    return service.read_artifacts(
        db,
        actor,
        limit=limit,
        cursor=cursor,
        state=state,
        kind=kind,
        data_state=freshness,
    )


@router.post(
    "/artifacts",
    response_model=ArtifactReceiptRead,
    operation_id="create_artifact",
    status_code=201,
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
):
    """Create a draft artifact, its first definition and its first saved evidence."""
    _assert_preparation_supported(body.spec, body.preparation)
    command = CommandRequest(
        operation="artifacts.create",
        idempotency_key=idempotency_key,
        path={},
        body=body.model_dump(mode="json"),
    )
    if body.preparation == "async":
        slot.release()
        outcome = _run_command(
            request,
            db,
            actor,
            command,
            handler=lambda context: enqueue_request(db, context, spec=body.spec, artifact=None),
            check_visibility=lambda: None,
        )
        return _receipt(response, outcome)
    prepared = service.prepare(actor, body.spec)
    slot.release()
    outcome = _run_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: service.create_artifact(db, context, body.spec, prepared),
        check_visibility=lambda: None,
    )
    return _receipt(
        response, outcome, location=f"/api/artifacts/{outcome.receipt.result_id}"
    )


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
):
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
):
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
    assert_artifact_revision(artifact, precondition)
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
):
    """Publish a new definition; every earlier payload, hash and pin stays exactly as it was."""
    _assert_preparation_supported(body.spec, body.preparation)
    artifact = _editable(db, active_workspace(actor).id, artifact_id)
    if artifact.kind != body.spec.kind:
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
        outcome = _run_command(
            request,
            db,
            actor,
            command,
            handler=lambda context: enqueue_request(
                db,
                context,
                spec=body.spec,
                artifact=_commanded(db, context, artifact_id, if_match),
            ),
            check_visibility=check_visibility,
        )
        return _receipt(response, outcome)
    db.rollback()
    prepared = service.prepare(actor, body.spec)
    slot.release()
    outcome = _run_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: service.add_version(
            db, context, _commanded(db, context, artifact_id, if_match), body.spec, prepared
        ),
        check_visibility=check_visibility,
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
):
    """Re-materialize the head definition against current inputs, or refuse the whole command."""
    artifact = _editable(db, active_workspace(actor).id, artifact_id)
    if artifact.head_version_id is None:
        raise HTTPException(409, detail={"code": "artifact_has_no_definition"})
    version = db.get(ArtifactVersion, artifact.head_version_id)
    spec = _spec_of(version)
    _assert_preparation_supported(spec, body.preparation)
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
        outcome = _run_command(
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
        )
        return _receipt(response, outcome)
    db.rollback()
    prepared = service.prepare(actor, spec)
    slot.release()
    outcome = _run_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: service.refresh_artifact(
            db,
            context,
            _commanded(db, context, artifact_id, if_match),
            version,
            prepared,
        ),
        check_visibility=check_visibility,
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
    idempotency_key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
):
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

    outcome = _run_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: service.archive_artifact(
            db, context, _commanded(db, context, artifact_id, if_match, require_active=False)
        ),
        check_visibility=check_visibility,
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
):
    """Read exact saved evidence after its complete owning chain is authorized."""
    return service.read_materialization(db, actor, materialization_id)


@router.get(
    "/artifact-materialization-requests",
    response_model=ArtifactRequestPage,
    operation_id="list_artifact_materialization_requests",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_artifact_requests(
    request: Request,
    artifact_id: UUID | None = Query(None),
    state: str | None = Query(None, pattern="^(queued|running|succeeded|failed|cancelled)$"),
    limit: int = Query(25, ge=1, le=ARTIFACT_PAGE_MAX),
    cursor: str | None = Query(None, max_length=512),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Rediscover this workspace's durable materialization requests newest first."""
    return read_requests(
        db, actor, artifact_id=artifact_id, state=state, limit=limit, cursor=cursor
    )


@router.get(
    "/artifact-materialization-requests/{request_id}",
    response_model=ArtifactRequestRead,
    operation_id="get_artifact_materialization_request",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_artifact_request(
    request: Request,
    request_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Read one durable materialization request and its terminal outcome."""
    return read_request(db, actor, request_id)


@router.post(
    "/artifact-materialization-requests/{request_id}/cancel",
    response_model=ArtifactReceiptRead,
    operation_id="cancel_artifact_materialization_request",
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def post_artifact_request_cancel(
    request: Request,
    response: Response,
    request_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
):
    """Request cancellation; a running attempt publishes nothing once it is cancelled."""
    command = CommandRequest(
        operation="artifacts.cancel_materialization",
        idempotency_key=idempotency_key,
        path={"request_id": str(request_id)},
        body={},
    )
    outcome = _run_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: cancel_request(db, context, request_id),
        check_visibility=lambda: read_request(db, actor, request_id),
    )
    return _receipt(response, outcome)
