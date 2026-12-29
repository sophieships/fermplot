import inspect
from collections.abc import Callable, Coroutine, Generator, Iterable, Iterator
from contextlib import contextmanager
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
    TEXT,
    coded_refusal,
    declare_refusal,
    declare_validation_bodies,
    refusal_body,
)
from app.auth import (
    PLANNING_LIMITS,
    active_workspace,
    apply_receipt_headers,
    get_authorization_context,
    optional_idempotency_key,
    parse_id_or_not_found,
    require_auth,
    require_idempotency_key,
    require_platform_admin,
)
from app.core.delegated_inventory import allowance_for
from app.kernel.refusals import BatchRefusal, Refusal, RefusalKind
from app.kernel.wire import IDEMPOTENCY_KEY_HEADER, NO_STORE, versioned_etag
from app.models.domain import ChangeReason, CommandReceipt
from app.schemas.auth import Principal
from app.schemas.capabilities import SwitchableCapability
from app.schemas.common import CommandReceiptRead
from app.schemas.runs import RunCommandReceiptRead, RunCommandResultRead
from app.services.audit import resolve_command_change_reason
from app.services.audit_context import AuditContext
from app.services.command_receipts import (
    CommandContext,
    CommandOutcome,
    CommandRequest,
    CommandResult,
    _execute_command,
    replay_command,
)
from app.services.global_commands import run_global_command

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


def _route_class(
    wrap: Callable[[RouteHandler], RouteHandler], *, validation_code: str | None = None
) -> type[APIRoute]:
    class PolicyRoute(APIRoute):
        invalid_request_code = validation_code

        def get_route_handler(self) -> RouteHandler:
            return wrap(super().get_route_handler())

    return PolicyRoute


@contextmanager
def private_refusals() -> Generator[None]:
    """Attach no-store cache headers to any HTTPException or Refusal raised in the block."""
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
    """Wrap routes with no-store headers, optional body limits, and coded validation refusals.

    ``max_body`` runs before parsing and dependencies; streaming errors (413/400) bypass the
    endpoint's refusal policy.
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
                    raise Refusal(
                        RefusalKind.INVALID,
                        invalid_request_code,
                        message="Check the request fields and try again.",
                        headers=NO_STORE,
                    ) from exc
            response.headers.update(NO_STORE)
            return response

        return no_store

    return _route_class(wrap, validation_code=invalid_request_code)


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
    change_reason: ChangeReason | str | None = None,
    change_reason_note: str | None = None,
) -> CommandOutcome:
    """Run a scoped command with the actor and workspace role resolved at admission.

    A null capability is for the operations no capability switches off
    (``UNGATED_OPERATIONS`` in the runner).
    """
    reason, note = resolve_command_change_reason(
        getattr(command, "body", None) or {}, change_reason, change_reason_note
    )
    return _execute_command(
        db,
        capability=capability,
        actor=actor,
        audit=AuditContext.from_request(
            request, actor, change_reason=reason, change_reason_note=note
        ),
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
    change_reason: ChangeReason | str | None = None,
    change_reason_note: str | None = None,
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
        change_reason=change_reason,
        change_reason_note=change_reason_note,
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
    change_reason: ChangeReason | str | None = None,
    change_reason_note: str | None = None,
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
        change_reason=change_reason,
        change_reason_note=change_reason_note,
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


def command_receipt[ReceiptT: CommandReceiptRead[Any]](
    receipt: CommandReceipt, model: type[ReceiptT], *, result: BaseModel
) -> ReceiptT:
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
    schemas["IdempotencyKeyInvalid"] = refusal_body(
        coded_refusal("idempotency_key_invalid", message=TEXT)
    )
    schemas["IdempotencyKeyRequired"] = refusal_body(
        coded_refusal("idempotency_key_required", message=TEXT)
    )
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
            bodies = {"idempotency_key_invalid": invalid}
            if required:
                bodies["idempotency_key_required"] = missing
            declare_validation_bodies(operation, bodies)


_RUNNERS: tuple[Callable[..., object], ...] = (
    _execute_command,
    replay_command,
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


def _reaches_runner(
    call: object, seen: set[int], runners: tuple[Callable[..., object], ...]
) -> bool:
    # Read from the code each function references: a route's runner is called in its body,
    # not taken as a dependency.
    call = inspect.unwrap(call) if callable(call) else call
    if any(call is runner for runner in runners):
        return True
    if (
        not isinstance(call, FunctionType)
        or not call.__module__.startswith("app.")
        or id(call) in seen
    ):
        return False
    seen.add(id(call))
    return any(_reaches_runner(value, seen, runners) for value in _referenced(call))


def _runs_command(
    dependant: Dependant, seen: set[int], runners: tuple[Callable[..., object], ...]
) -> bool:
    return _reaches_runner(dependant.call, seen, runners) or any(
        _runs_command(inner, seen, runners) for inner in dependant.dependencies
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
    """Declare the refusals shared by the route's authorization, validation, and command policies.

    Statuses 403, 404 and 409 include the coded ``Refused`` body beside the route's own
    details. A route that calls the workspace or platform command runner names
    ``command_busy`` and its ``Retry-After`` header in the 409 response.
    """
    schemas = document["components"]["schemas"]
    schemas[REFUSED] = refusal_body({"$ref": "#/components/schemas/CodedRefusal"})
    schemas["CommandBusy"] = refusal_body(coded_refusal("command_busy"))
    busy = {"command_busy": {"$ref": "#/components/schemas/CommandBusy"}}
    schemas["InvalidDevPersona"] = refusal_body(coded_refusal("invalid_dev_persona", message=TEXT))
    schemas["InvalidWorkspaceId"] = refusal_body(
        coded_refusal("invalid_workspace_id", message=TEXT)
    )
    for route in routes:
        if not isinstance(route.original_route, APIRoute) or not route.include_in_schema:
            continue
        declared: dict[int, str] = {}
        for dependency, status_code, description in _SHARED_REFUSALS:
            if _takes(route.dependant, dependency):
                declared.setdefault(status_code, description)
        runners = (
            (*_RUNNERS, run_global_command)
            if _takes(route.dependant, require_platform_admin)
            else _RUNNERS
        )
        command = _runs_command(route.dependant, set(), runners)
        if command:
            declared[409] = f"{declared.get(409, _CONFLICT)}, or was busy"
        authenticates = _takes(route.dependant, require_auth)
        selects_workspace = _takes(route.dependant, get_authorization_context)
        validation_code = getattr(route.original_route, "invalid_request_code", None)
        assert route.methods is not None
        for method in route.methods:
            operation = document["paths"][route.path_format][method.lower()]
            validation = {}
            if authenticates:
                validation["invalid_dev_persona"] = {
                    "$ref": "#/components/schemas/InvalidDevPersona"
                }
            if selects_workspace or allowance_for(f"{method} {route.path_format}") is not None:
                validation["invalid_workspace_id"] = {
                    "$ref": "#/components/schemas/InvalidWorkspaceId"
                }
            if validation_code is not None:
                validation[validation_code] = refusal_body(
                    coded_refusal(validation_code, message=TEXT)
                )
            if validation:
                declare_validation_bodies(operation, validation)
            for status_code, description in declared.items():
                runner = command and status_code == 409
                declare_refusal(
                    operation,
                    status_code,
                    description,
                    headers=RETRY_AFTER if runner else None,
                    named=busy if runner else None,
                )
