"""Route behaviour shared by the private artifact, board and template families.

Every response, including a refusal, is private and unstored, and every typed command
outcome maps to one stable status code rather than leaking a traceback or a database
error to the caller.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from app.db.database import ScientificReadUnavailable
from app.services.artifacts import InputsChanged
from app.services.command_receipts import (
    CommandBusyError,
    IdempotencyKeyMismatchError,
    PreconditionFailedError,
    PreconditionRequiredError,
)
from app.services.scientific_queries import QueryRefused

NO_STORE = {"Cache-Control": "private, no-store"}


def no_store_route(invalid_request_code: str) -> type[APIRoute]:
    """Build the route class this family's router uses.

    Every response, refusals included, is private and unstored. A malformed request
    body answers with ``invalid_request_code`` rather than escaping to FastAPI's
    default handler, which sets no cache directive. Preparation reads through the same
    bounded scientific services the typed queries do and refuses in the same two ways,
    so those refusals are rendered exactly as ``QueryRoute`` renders them rather than
    reaching the caller as an unhandled ``500``.
    """

    class NoStoreRoute(APIRoute):
        def get_route_handler(self):
            handler = super().get_route_handler()

            async def no_store(request: Request):
                try:
                    response = await handler(request)
                except RequestValidationError as exc:
                    raise HTTPException(
                        422, detail={"code": invalid_request_code}, headers=NO_STORE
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

    return NoStoreRoute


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
