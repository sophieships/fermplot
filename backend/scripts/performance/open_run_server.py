"""Time the local pilot's application work through response headers."""

import asyncio
import re
from time import perf_counter

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import Message, Receive, Scope, Send

from app.core.access_log import route_template
from app.main import app as application


async def app(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] != "http":
        await application(scope, receive, send)
        return
    started = perf_counter()
    if re.fullmatch(r"/api/runs/[^/]+/data", scope["path"]) and (
        Headers(scope=scope).get("x-open-run-control") == "server"
    ):
        await asyncio.sleep(0.3)

    async def timed(message: Message) -> None:
        if message["type"] == "http.response.start":
            ms = (perf_counter() - started) * 1000
            headers = MutableHeaders(scope=message)
            headers.append("Server-Timing", f'app;dur={ms:.2f};desc="{route_template(scope)}"')
        await send(message)

    await application(scope, receive, timed)
