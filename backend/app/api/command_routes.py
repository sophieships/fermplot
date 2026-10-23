"""Shared private-response policies, bounded batch validation and command errors."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.capabilities import PLANNING_LIMITS
from app.core.commands import apply_receipt_headers, versioned_etag
from app.kernel.wire import NO_STORE
from app.db.database import ScientificReadUnavailable
from app.models.domain import CommandReceipt
from app.schemas.auth import Principal
from app.schemas.capabilities import CapabilityName
from app.schemas.common import CommandReceiptRead
from app.services.audit_context import AuditContext
from app.services.artifacts import InputsChanged
from app.services.command_receipts import (
    _execute_command,
    CommandBusyError,
    CommandContext,
    CommandOutcome,
    CommandRequest,
    CommandResult,
    IdempotencyKeyMismatchError,
    PreconditionFailedError,
    PreconditionRequiredError,
)
from app.services.experiment_refusals import ExperimentRefused
from app.services.run_bounds import InvalidRunFilter
from app.services.scientific_queries import QueryRefused
from app.services.scientific_catalog import CatalogueEpochChanged

RouteHandler = Callable[[Request], Awaitable[Response]]
ErrorPolicy = Callable[[], AbstractContextManager[None]]


@dataclass(frozen=True)
class BodyLimit:
    """The streamed byte ceiling and refusal code for a request."""

    maximum: int
    error_code: str


async def _read_bounded_body(
    request: Request, limit: BodyLimit, *, headers: dict[str, str] | None = None
) -> None:
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit.maximum:
            raise HTTPException(413, detail={"code": limit.error_code}, headers=headers)
        chunks.append(chunk)
    request._body = b"".join(chunks)


def _route_class(wrap: Callable[[RouteHandler], RouteHandler]) -> type[APIRoute]:
    class PolicyRoute(APIRoute):
        """Apply the router's response policy around FastAPI request handling."""

        def get_route_handler(self) -> RouteHandler:
            """Wrap parsing, dependencies and endpoint execution in their shared policy."""
            return wrap(super().get_route_handler())

    return PolicyRoute


@contextmanager
def http_errors() -> Iterator[None]:
    """Keep HTTP refusals private without translating other exception types."""
    try:
        yield
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **NO_STORE}
        raise


@contextmanager
def query_errors() -> Iterator[None]:
    """Translate whole-query and prepared-study refusals and keep HTTP refusals private."""
    with http_errors():
        try:
            yield
        except QueryRefused as exc:
            raise exc.as_http() from exc
        except ExperimentRefused as exc:
            raise HTTPException(exc.status, detail={"code": exc.code}) from exc


@contextmanager
def experiment_read_errors() -> Iterator[None]:
    """Translate whole-query and prepared-study refusals and answer every hidden object alike."""
    with query_errors():
        try:
            yield
        except HTTPException as exc:
            if exc.status_code == 404:
                exc.detail = {"code": "not_found"}
            raise


@contextmanager
def preparation_errors() -> Iterator[None]:
    """Translate preparation budget exhaustion as well as whole-query refusals."""
    with query_errors():
        try:
            yield
        except ScientificReadUnavailable as exc:
            raise HTTPException(
                503,
                detail={"code": "scientific_read_unavailable"},
                headers={**NO_STORE, "Retry-After": "1"},
            ) from exc


def no_store_route(
    invalid_request_code: str | None,
    *,
    max_body: BodyLimit | None = None,
    refusals: ErrorPolicy = http_errors,
) -> type[APIRoute]:
    """Keep responses private with the family's validation and refusal policy.

    A null validation code leaves validation to the application's handler. A body
    limit runs before parsing and dependencies; errors raised by streaming itself
    remain outside the endpoint's refusal policy.
    """
    def wrap(handler: RouteHandler) -> RouteHandler:
        async def no_store(request: Request) -> Response:
            if max_body is not None:
                await _read_bounded_body(request, max_body, headers=NO_STORE)
            with refusals():
                try:
                    response = await handler(request)
                except RequestValidationError as exc:
                    if invalid_request_code is None:
                        raise
                    raise HTTPException(
                        422, detail={"code": invalid_request_code}, headers=NO_STORE
                    ) from exc
            response.headers.update(NO_STORE)
            return response

        return no_store

    return _route_class(wrap)


@contextmanager
def run_filter_errors() -> Iterator[None]:
    """Translate a refused run discovery filter to its 422 with the plain-text detail."""
    try:
        yield
    except InvalidRunFilter as exc:
        raise HTTPException(422, detail=str(exc)) from exc


def _batch_diagnostics(
    exc: RequestValidationError, error_code: str, union_members: frozenset[str]
) -> dict:
    errors = exc.errors()
    return {
        "code": error_code,
        "errors": [
            {
                "pointer": "/"
                + "/".join(
                    str(part).replace("~", "~0").replace("/", "~1")
                    for part in error["loc"]
                    if part != "body" and part not in union_members
                ),
                "code": error["type"],
            }
            for error in errors[:100]
        ],
        "error_total": len(errors),
    }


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
                raise HTTPException(
                    422, detail=_batch_diagnostics(exc, error_code, union_members)
                ) from exc

        return bounded_handler

    return _route_class(wrap)


def _command_http_error(
    exc: CommandBusyError | IdempotencyKeyMismatchError | PreconditionRequiredError
    | PreconditionFailedError,
) -> HTTPException:
    if isinstance(exc, CommandBusyError):
        return HTTPException(
            409, detail={"code": "command_busy"}, headers={"Retry-After": "1"}
        )
    if isinstance(exc, IdempotencyKeyMismatchError):
        return HTTPException(409, detail={"code": "idempotency_key_mismatch"})
    if isinstance(exc, PreconditionRequiredError):
        return HTTPException(428, detail={"code": "precondition_required"})
    return HTTPException(
        412,
        detail={
            "code": "precondition_failed",
            "current_record_revision": str(exc.current_record_revision),
            "etag": exc.etag,
        },
    )


@contextmanager
def command_errors() -> Iterator[None]:
    """Translate command contention, idempotency and revision refusals to HTTP errors."""
    try:
        yield
    except (
        CommandBusyError, IdempotencyKeyMismatchError,
        PreconditionRequiredError, PreconditionFailedError,
    ) as exc:
        raise _command_http_error(exc) from exc


@contextmanager
def planning_command_errors() -> Iterator[None]:
    """Translate catalogue changes and prepared-study refusals as well as the common ones."""
    with command_errors():
        try:
            yield
        except CatalogueEpochChanged as exc:
            raise HTTPException(
                409, detail={"code": "scientific_catalogue_changed"},
                headers={"Retry-After": "1"},
            ) from exc
        except ExperimentRefused as exc:
            raise HTTPException(exc.status, detail={"code": exc.code}, headers=NO_STORE) from exc


@contextmanager
def artifact_command_errors() -> Iterator[None]:
    """Translate changed artifact inputs as well as the common command refusals."""
    with command_errors():
        try:
            yield
        except InputsChanged as exc:
            raise HTTPException(
                409, detail={"code": "inputs_changed"}, headers={"Retry-After": "1"}
            ) from exc


@contextmanager
def move_command_errors() -> Iterator[None]:
    """Translate move contention, idempotency and missing-revision refusals."""
    try:
        yield
    except (CommandBusyError, IdempotencyKeyMismatchError, PreconditionRequiredError) as exc:
        raise _command_http_error(exc) from exc


def run_scoped_command(
    request: Request,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    *,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], None],
    minimum_role: str,
    capability: CapabilityName | None,
    errors: ErrorPolicy,
) -> CommandOutcome:
    """Forward a command and request attribution under its domain's HTTP error policy.

    A null capability is reserved for the one control command that stays available while
    its capability is disabled.
    """
    with errors():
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


def command_receipt[ReceiptT: CommandReceiptRead](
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


def versioned_command_response[ReceiptT: CommandReceiptRead, ResultT: BaseModel](
    response: Response,
    outcome: CommandOutcome,
    model: type[ReceiptT],
    result_model: type[ResultT],
    *,
    location: str | None = None,
) -> ReceiptT:
    """Return a versioned reference receipt with its retained result ETag and replay marker."""
    receipt = outcome.receipt
    apply_receipt_headers(
        response, receipt, replayed=outcome.replayed,
        etag=versioned_etag(receipt.result_kind, receipt.result_id, receipt.result_record_revision),
        location=location,
    )
    return command_receipt(
        receipt, model,
        result=result_model(
            kind=receipt.result_kind,
            id=receipt.result_id,
            record_revision=str(receipt.result_record_revision),
        ),
    )
