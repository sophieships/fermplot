"""Shared plumbing for driving the MCP adapter against the real API in tests."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from uuid import UUID

import anyio
import httpx2 as httpx
import uvicorn
from mcp.client._memory import InMemoryTransport
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from sqlalchemy import text

from app.mcp.client import FermplotApi
from app.mcp.journal import CommandJournal
from app.mcp.settings import (
    API_ORIGIN,
    API_TOKEN,
    APP_ORIGIN,
    WORKSPACE_ID,
    AdapterSettings,
    DelegatedCredential,
)
from app.mcp.tools import build_server
from tests.password_fixtures import suite_password_hash

BACKEND = Path(__file__).resolve().parents[1]
APP_ORIGIN_URL = "http://app.test"
SUITE_PASSWORD = "mcp-suite-password"
SCIENTIST_EMAIL = "developer@fermplot.local"


def grant_suite_password(db) -> None:
    """Give every seeded account the suite password, so a scientist can sign in under JWT auth.

    Only a signed-in scientist or admin may mint a delegated credential; the development
    persona cannot, so these suites run with ``AUTH_MODE=jwt`` and a real session.
    """
    db.execute(
        text("UPDATE users SET password_hash = :hash"),
        {"hash": suite_password_hash(SUITE_PASSWORD)},
    )


def sign_in(client, email: str = SCIENTIST_EMAIL) -> None:
    """Sign the client in as one seeded human; the session cookie stays on the client."""
    answered = client.post("/api/auth/login", json={"email": email, "password": SUITE_PASSWORD})
    assert answered.status_code == 200, answered.text


def settings_for(api_origin: str, workspace_id: UUID) -> AdapterSettings:
    """Build adapter settings the way the environment would supply them."""
    return AdapterSettings.from_environment(
        {API_ORIGIN: api_origin, WORKSPACE_ID: str(workspace_id), APP_ORIGIN: APP_ORIGIN_URL}
    )


def adapter_over(
    http_client, settings: AdapterSettings, secret: str, journal: CommandJournal | None = None
):
    """Return an in-process MCP server whose API client is the given httpx client."""
    api = FermplotApi(http_client, settings, DelegatedCredential(secret))
    return build_server(api, settings, journal)


def call(server, name: str, arguments: dict):
    """Drive one tool call through the SDK's in-memory client session."""

    async def scenario():
        async with InMemoryTransport(server) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await session.call_tool(name, arguments)

    return anyio.run(scenario)


def refusal(result) -> dict:
    """Return the structured refusal an error result carries.

    A crash inside a tool carries no JSON, only the SDK's generic sentence; it is returned
    under ``code: "unexpected"`` so the assertion that follows names what went wrong.
    """
    assert result.is_error, result
    text = result.content[0].text
    _, separator, payload = text.partition(": ")
    if not separator:
        return {"code": "unexpected", "text": text}
    return json.loads(payload)


def body(result) -> dict:
    """Return the structured content of a successful result."""
    assert result.is_error is False, result.content
    return result.structured_content


@contextmanager
def live_api(app, *, log_config=uvicorn.config.LOGGING_CONFIG):
    """Serve the app on a loopback port in a thread and yield its origin."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            lifespan="on",
            log_config=log_config,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = threading.Event()
    while not server.started:
        if thread.is_alive() is False:
            raise RuntimeError("uvicorn exited before it started")
        deadline.wait(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def adapter_environment(settings: AdapterSettings, secret: str) -> dict[str, str]:
    """Return the environment a launcher hands the packaged adapter."""
    return {
        **{key: value for key, value in os.environ.items() if key.startswith("FERMPLOT_")},
        API_ORIGIN: settings.api_origin,
        API_TOKEN: secret,
        WORKSPACE_ID: str(settings.workspace_id),
        APP_ORIGIN: settings.app_origin,
    }


@asynccontextmanager
async def stdio_session(settings: AdapterSettings, secret: str):
    """Spawn ``python -m app.mcp`` as the packaged stdio server and yield a client session."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp"],
        env=adapter_environment(settings, secret),
        cwd=str(BACKEND),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


def lose_first_response(http_client, path_suffix: str, method: str = "POST") -> None:
    """Drop the first response to a method on a path, after the API has handled the request."""
    armed = {"once": True}

    def drop(response: httpx.Response) -> None:
        request = response.request
        if armed["once"] and request.method == method and request.url.path.endswith(path_suffix):
            armed["once"] = False
            raise httpx.ReadTimeout("response lost", request=request)

    http_client.event_hooks["response"].insert(0, drop)
