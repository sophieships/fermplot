"""A route class that keeps every response of a router private and unstored."""

from fastapi import HTTPException, Request
from fastapi.routing import APIRoute

CACHE_CONTROL = "private, no-store"


class NoStoreRoute(APIRoute):
    """Apply ``Cache-Control: private, no-store`` to results and to every raised refusal."""

    def get_route_handler(self):
        """Wrap the handler so refusals carry the same header as successes."""
        handler = super().get_route_handler()

        async def no_store(request: Request):
            try:
                response = await handler(request)
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), "Cache-Control": CACHE_CONTROL}
                raise
            response.headers["Cache-Control"] = CACHE_CONTROL
            return response

        return no_store
