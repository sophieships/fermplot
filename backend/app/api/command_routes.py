"""Shared private-response policies, bounded batch validation and command errors."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from app.core.http import NO_STORE
from app.db.database import ScientificReadUnavailable
from app.services.artifacts import InputsChanged
from app.services.command_receipts import (
    CommandBusyError,
    IdempotencyKeyMismatchError,
    PreconditionFailedError,
    PreconditionRequiredError,
)
from app.services.scientific_queries import QueryRefused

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
    """Translate whole-query refusals and keep HTTP refusals private."""
    with http_errors():
        try:
            yield
        except QueryRefused as exc:
            raise exc.as_http() from exc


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
    limit = BodyLimit(4 * 1024 * 1024, "command_body_too_large")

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


@contextmanager
def command_errors() -> Iterator[None]:
    """Translate typed command outcomes into their stable HTTP responses.

    Raises:
        HTTPException: 409 for a changed input vector, a busy command or a reused
            idempotency key, 428 for a missing precondition and 412 for a stale one.
    """
    try:
        yield
    except InputsChanged as exc:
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
