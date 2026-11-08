"""Refuse NUL characters in the decoded request before any route uses them."""

from fastapi import Request
from starlette.datastructures import UploadFile

from app.core.null_text import nul_location
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE


def _refuse(location: list[str | int]) -> Refusal:
    return Refusal(RefusalKind.INVALID, "nul_character", location=location, headers=NO_STORE)


def refuse_nul_characters(request: Request) -> None:
    """Refuse a NUL in the path, a query parameter or the body FastAPI parsed.

    Raises:
        Refusal: 422 ``nul_character`` naming the first location that carries NUL.
    """
    if nul_location(request.scope["path"]) is not None:
        raise _refuse(["path"])
    for name, value in request.query_params.multi_items():
        if nul_location(name) is not None or nul_location(value) is not None:
            raise _refuse(["query", name])
    # FastAPI parses the route's body before it solves dependencies, and Starlette keeps
    # the parsed value on this Request; reading the caches avoids a second parse.
    form = request._form
    if form is not None:
        for name, value in form.multi_items():
            text = value.filename if isinstance(value, UploadFile) else value
            if nul_location(name) is not None or nul_location(text) is not None:
                raise _refuse(["body", name])
    location = nul_location(getattr(request, "_json", None))
    if location is not None:
        raise _refuse(["body", *location])
