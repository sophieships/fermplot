"""Shared private-response policies, bounded batch validation and command transport."""

import inspect
from collections.abc import Callable, Coroutine, Generator, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from types import CodeType, FunctionType, ModuleType
from typing import Any
from uuid import UUID

from fastapi import HTTPException, Request, Response
from fastapi.dependencies.models import Dependant
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute, RouteContext
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from app.api.admission import PreparationSlot
from app.api.refusals import (
    BODY_PARSE_ERROR,
    REFUSED,
    RETRY_AFTER,
    coded_refusal,
    declare_bodies,
    declare_refusal,
    refusal_body,
)
from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    parse_id_or_not_found,
    require_platform_admin,
)
from app.core.capabilities import PLANNING_LIMITS
from app.core.commands import (
    IDEMPOTENCY_KEY_HEADER,
    apply_receipt_headers,
    optional_idempotency_key,
    require_idempotency_key,
)
from app.kernel.refusals import BatchRefusal, Refusal
from app.kernel.wire import NO_STORE, versioned_etag
from app.models.domain import CommandReceipt
from app.schemas.auth import Principal
from app.schemas.capabilities import SwitchableCapability
from app.schemas.common import CommandReceiptRead
from app.schemas.runs import RunCommandReceiptRead, RunCommandResultRead
from app.services.audit_context import AuditContext
from app.services.command_receipts import (
    CommandContext,
    CommandOutcome,
    CommandRequest,
    CommandResult,
    _execute_command,
    replay_command,
)
from app.services.platform_commands import execute_platform_command, lock_catalog

RouteHandler = Callable[[Request], Coroutine[object, None, Response]]


@dataclass(frozen=True)
class BodyLimit:
    """The streamed byte ceiling and refusal code for a request."""

    maximum: int
    error_code: str


async def _read_bounded_body(
    request: Request, limit: BodyLimit, *, headers: dict[str, str] | None = None
) -> None:
    chunks, size = [], 0
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit.maximum:
                raise HTTPException(413, detail={"code": limit.error_code}, headers=headers)
            chunks.append(chunk)
    except ClientDisconnect:
        raise HTTPException(400, detail=BODY_PARSE_ERROR, headers=headers) from None
    request._body = b"".join(chunks)


def _route_class(wrap: Callable[[RouteHandler], RouteHandler]) -> type[APIRoute]:
    class PolicyRoute(APIRoute):
        """Apply the router's response policy around FastAPI request handling."""

        def get_route_handler(self) -> RouteHandler:
            """Wrap parsing, dependencies and endpoint execution in their shared policy."""
            return wrap(super().get_route_handler())

    return PolicyRoute


@contextmanager
def private_refusals() -> Generator[None]:
    """Keep every refusal raised inside the block out of shared caches."""
    try:
        yield
    except (HTTPException, Refusal) as exc:
        exc.headers = {**(exc.headers or {}), **NO_STORE}
        raise


def _pagination_out_of_bounds(exc: RequestValidationError) -> bool:
    return any(
        error["loc"] in {("query", "offset"), ("query", "pin_offset"), ("query", "page")}
        and error["type"] in {"greater_than_equal", "less_than_equal"}
        for error in exc.errors()
    )


def no_store_route(
    invalid_request_code: str,
    *,
    max_body: BodyLimit | None = None,
) -> type[APIRoute]:
    """Keep responses and refusals private with the family's validation policy.

    A body limit runs before parsing and dependencies; errors raised by streaming itself
    remain outside the endpoint's refusal policy.
    """

    def wrap(handler: RouteHandler) -> RouteHandler:
        async def no_store(request: Request) -> Response:
            if max_body is not None:
                await _read_bounded_body(request, max_body, headers=NO_STORE)
            with private_refusals():
                try:
                    response = await handler(request)
                except RequestValidationError as exc:
                    if _pagination_out_of_bounds(exc):
                        raise
                    raise HTTPException(
                        422, detail={"code": invalid_request_code}, headers=NO_STORE
                    ) from exc
            response.headers.update(NO_STORE)
            return response

        return no_store

    return _route_class(wrap)


def _batch_refusal(
    exc: RequestValidationError, error_code: str, union_members: frozenset[str]
) -> BatchRefusal:
    errors = exc.errors()
    return BatchRefusal(
        error_code,
        [
            {
                "pointer": "/"
                + "/".join(
                    str(part).replace("~", "~0").replace("/", "~1")
                    for part in error["loc"]
                    if part != "body" and part not in union_members
                )
                + ("/schema_version" if error["type"] == "invalid_schema_version" else ""),
                "code": error["type"],
            }
            for error in errors[:100]
        ],
        error_total=len(errors),
    )


def batch_validation_route(
    error_code: str = "design_validation_failed",
    *,
    union_members: frozenset[str] = frozenset(
        {"FactorUpsert", "RetireDesignItem", "UnitUpsert", "ConditionValue", "ConditionClear"}
    ),
) -> type[APIRoute]:
    """Bound authored command bodies and batch diagnostics without adding cache headers."""
    limit = BodyLimit(PLANNING_LIMITS["command_bytes"], "command_body_too_large")

    def wrap(handler: RouteHandler) -> RouteHandler:
        async def bounded_handler(request: Request) -> Response:
            if request.method in {"PUT", "POST"}:
                await _read_bounded_body(request, limit)
            try:
                return await handler(request)
            except RequestValidationError as exc:
                if _pagination_out_of_bounds(exc):
                    raise
                raise _batch_refusal(exc, error_code, union_members) from exc

        return bounded_handler

    return _route_class(wrap)


def run_scoped_command(
    request: Request,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    *,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], object],
    minimum_role: str,
    capability: SwitchableCapability | None,
) -> CommandOutcome:
    """Run a scoped command with the actor and workspace role resolved at admission.

    A null capability is for the operations no capability switches off
    (``UNGATED_OPERATIONS`` in the runner).
    """
    return _execute_command(
        db,
        capability=capability,
        actor=actor,
        audit=AuditContext.from_request(request, actor),
        minimum_role=minimum_role,
        request=command,
        check_visibility=check_visibility,
        handler=handler,
    )


def run_prepared_command[Prepared](
    request: Request,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    slot: PreparationSlot,
    *,
    prepare: Callable[[], Prepared],
    handler: Callable[[CommandContext, Prepared], CommandResult],
    check_visibility: Callable[[], object],
    minimum_role: str,
    capability: SwitchableCapability | None,
) -> CommandOutcome:
    """Answer a committed key from its receipt, or prepare once and run the command.

    The receipt is looked up before the preparation, so a repeat of a committed command
    neither pays for a preparation it would discard nor is refused by one. The slot is
    given back as soon as the preparation ends.
    """
    outcome = replay_command(
        db,
        actor=actor,
        minimum_role=minimum_role,
        capability=capability,
        request=command,
        check_visibility=check_visibility,
    )
    if outcome is not None:
        return outcome
    prepared = prepare()
    slot.release()
    return run_scoped_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: handler(context, prepared),
        check_visibility=check_visibility,
        minimum_role=minimum_role,
        capability=capability,
    )


def run_command(
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    key: str | None,
    *,
    operation: str,
    target: tuple[str, str | UUID],
    minimum_role: str,
    visible: Callable[[Session, UUID, UUID], object],
    handler: Callable[[CommandContext, UUID], CommandResult],
    path: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    precondition: str | None = None,
) -> RunCommandReceiptRead:
    """Run one run-scoped command from its route and answer the wire receipt.

    ``target`` is the path id the command acts on, named as the receipt's path key.
    ``visible`` looks the target up inside the runner's lock and raises the generic
    not-found refusal when the workspace cannot see it. The run-scoped commands carry no
    capability gate, so each is named in ``UNGATED_OPERATIONS``.
    """
    name, raw_id = target
    scoped_id = parse_id_or_not_found(raw_id)
    workspace_id = active_workspace(actor).id

    def check_visibility() -> None:
        visible(db, workspace_id, scoped_id)

    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation=operation,
            idempotency_key=key,
            path={name: str(scoped_id), **(path or {})},
            body=body or {},
            precondition=precondition,
        ),
        handler=lambda context: handler(context, scoped_id),
        check_visibility=check_visibility,
        minimum_role=minimum_role,
        capability=None,
    )
    receipt = outcome.receipt
    apply_receipt_headers(response, receipt, replayed=outcome.replayed)
    return command_receipt(
        receipt,
        RunCommandReceiptRead,
        result=RunCommandResultRead.model_validate(
            {
                "kind": receipt.result_kind,
                "id": receipt.result_id,
                "data_revision": receipt.result_record_revision,
            }
        ),
    )


def run_platform_command[ResultT](
    db: Session,
    actor: Principal,
    *,
    operation: str,
    handler: Callable[[float], ResultT],
    serializer: Callable[[], None] | None = None,
    errors: AbstractContextManager[object] = nullcontext(),
) -> ResultT:
    """Run an admitted platform command and translate domain errors after rollback.

    ``errors`` wraps the whole command, so a translated refusal leaves nothing staged.
    """
    with errors:
        return execute_platform_command(
            db, actor=actor, operation=operation, handler=handler, serializer=serializer
        )


def run_catalog_command[ResultT](
    db: Session, actor: Principal, lock_key: int, stage: Callable[[], ResultT], *, operation: str
) -> ResultT:
    """Run a platform command on one global catalogue under that catalogue's lock."""
    return run_platform_command(
        db,
        actor,
        operation=operation,
        handler=lambda _deadline: stage(),
        serializer=lambda: lock_catalog(db, lock_key),
    )


def command_receipt[ReceiptT: CommandReceiptRead[Any]](
    receipt: CommandReceipt, model: type[ReceiptT], *, result: BaseModel
) -> ReceiptT:
    """Build the named wire receipt around the lane's typed result projection."""
    return model(
        receipt_id=receipt.id,
        operation=receipt.operation,
        idempotency_key=receipt.idempotency_key,
        status_code=receipt.status_code,
        committed_at=receipt.committed_at,
        result=result,
    )


def versioned_command_response[ReceiptT: CommandReceiptRead[Any], ResultT: BaseModel](
    response: Response,
    outcome: CommandOutcome,
    model: type[ReceiptT],
    result_model: type[ResultT],
    *,
    location: str | None = None,
) -> ReceiptT:
    """Return a versioned reference receipt with its retained result ETag and replay marker."""
    receipt = outcome.receipt
    result_id = receipt.result_id
    revision = receipt.result_record_revision
    if result_id is None or revision is None:
        raise ValueError(f"Receipt {receipt.id} has no versioned result")
    result = result_model.model_validate(
        {"kind": receipt.result_kind, "id": result_id, "record_revision": str(revision)}
    )
    apply_receipt_headers(
        response,
        receipt,
        replayed=outcome.replayed,
        etag=versioned_etag(receipt.result_kind, result_id, revision),
        location=location,
    )
    return command_receipt(receipt, model, result=result)


def _takes(dependant: Dependant, dependency: Callable[..., object]) -> bool:
    return dependant.call is dependency or any(
        _takes(inner, dependency) for inner in dependant.dependencies
    )


def declare_idempotency_keys(routes: Iterable[RouteContext], document: dict[str, Any]) -> None:
    """Declare the key header on each operation as the route's key dependency reads it.

    The header is required where the route takes ``require_idempotency_key``, and the 422
    names the refusals that dependency answers.
    """
    schemas = document["components"]["schemas"]
    schemas["IdempotencyKeyInvalid"] = refusal_body(coded_refusal("idempotency_key_invalid"))
    schemas["IdempotencyKeyRequired"] = refusal_body(coded_refusal("idempotency_key_required"))
    invalid = {"$ref": "#/components/schemas/IdempotencyKeyInvalid"}
    missing = {"$ref": "#/components/schemas/IdempotencyKeyRequired"}
    for route in routes:
        if not isinstance(route.original_route, APIRoute) or not route.include_in_schema:
            continue
        required = _takes(route.dependant, require_idempotency_key)
        if not required and not _takes(route.dependant, optional_idempotency_key):
            continue
        assert route.methods is not None
        for method in route.methods:
            operation = document["paths"][route.path_format][method.lower()]
            for parameter in operation["parameters"]:
                if parameter["in"] == "header" and parameter["name"] == IDEMPOTENCY_KEY_HEADER:
                    parameter["required"] = required
            declare_bodies(
                operation, 422, "Validation Error", *([missing] if required else []), invalid
            )


_RUNNERS: tuple[Callable[..., object], ...] = (
    _execute_command,
    replay_command,
    execute_platform_command,
)


def _names(code: CodeType) -> Iterator[str]:
    yield from code.co_names
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            yield from _names(constant)


def _referenced(function: FunctionType) -> Iterator[object]:
    names = set(_names(function.__code__))
    for name in names:
        value = function.__globals__.get(name)
        if isinstance(value, ModuleType):
            if value.__name__.startswith("app."):
                yield from (getattr(value, member) for member in names if hasattr(value, member))
        elif value is not None:
            yield value
    for cell in function.__closure__ or ():
        try:
            value = cell.cell_contents
        except ValueError:
            continue
        yield value


def _reaches_runner(call: object, seen: set[int]) -> bool:
    # Read from the code each function references: a route's runner is called in its body,
    # not taken as a dependency.
    call = inspect.unwrap(call) if callable(call) else call
    if any(call is runner for runner in _RUNNERS):
        return True
    if (
        not isinstance(call, FunctionType)
        or not call.__module__.startswith("app.")
        or id(call) in seen
    ):
        return False
    seen.add(id(call))
    return any(_reaches_runner(value, seen) for value in _referenced(call))


def _runs_command(dependant: Dependant, seen: set[int]) -> bool:
    return _reaches_runner(dependant.call, seen) or any(
        _runs_command(inner, seen) for inner in dependant.dependencies
    )


_CONFLICT = "The request conflicts with the current state"
_SHARED_REFUSALS: tuple[tuple[Callable[..., object], int, str], ...] = (
    (require_idempotency_key, 409, _CONFLICT),
    (optional_idempotency_key, 409, _CONFLICT),
    (get_authorization_context, 403, "The caller sees the object, but its role may not do this"),
    (get_authorization_context, 404, "No such workspace or object, or the caller cannot see it"),
    (get_authorization_context, 409, "The request names no workspace, or conflicts with its state"),
    (require_platform_admin, 403, "The caller is not a platform administrator"),
)


def declare_shared_refusals(routes: Iterable[RouteContext], document: dict[str, Any]) -> None:
    """Declare the 403, 404 and 409 that each route's authorization dependency or command answers.

    Each is the coded ``Refused`` body beside the details the route names itself. A route
    that calls the workspace or platform command runner also names ``command_busy`` and
    the ``Retry-After`` it sets in its 409.
    """
    schemas = document["components"]["schemas"]
    schemas[REFUSED] = refusal_body({"$ref": "#/components/schemas/CodedRefusal"})
    schemas["CommandBusy"] = refusal_body(coded_refusal("command_busy"))
    busy = {"command_busy": {"$ref": "#/components/schemas/CommandBusy"}}
    for route in routes:
        if not isinstance(route.original_route, APIRoute) or not route.include_in_schema:
            continue
        declared: dict[int, str] = {}
        for dependency, status_code, description in _SHARED_REFUSALS:
            if _takes(route.dependant, dependency):
                declared.setdefault(status_code, description)
        command = _runs_command(route.dependant, set())
        if command:
            declared[409] = f"{declared.get(409, _CONFLICT)}, or was busy"
        assert route.methods is not None
        for method in route.methods:
            operation = document["paths"][route.path_format][method.lower()]
            for status_code, description in declared.items():
                runner = command and status_code == 409
                declare_refusal(
                    operation,
                    status_code,
                    description,
                    headers=RETRY_AFTER if runner else None,
                    named=busy if runner else None,
                )
