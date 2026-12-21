"""Time the local pilot's application work through response headers."""

import asyncio
import os
import re
from time import perf_counter

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import Message, Receive, Scope, Send

from app.core.access_log import route_template
from app.main import app as application

DELAY_MS = int(os.environ["FERMPLOT_OPEN_RUN_DELAY_MS"])


async def app(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] != "http":
        await application(scope, receive, send)
        return
    started = perf_counter()

    async def timed(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            # Sleeping before the handler would remove contention with the other panel reads.
            if re.fullmatch(r"/api/runs/[^/]+/data", scope["path"]) and (
                Headers(scope=scope).get("x-open-run-control") == "server"
            ):
                await asyncio.sleep(DELAY_MS / 1000)
                headers["X-Open-Run-Delay-Ms"] = str(DELAY_MS)
            ms = (perf_counter() - started) * 1000
            headers.append("Server-Timing", f'app;dur={ms:.2f};desc="{route_template(scope)}"')
        await send(message)

    await application(scope, receive, timed)
