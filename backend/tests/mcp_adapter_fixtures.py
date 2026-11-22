"""Shared MCP adapter settings, scripted HTTP responses and tool calls."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid4

import httpx2 as httpx
from mcp.client._memory import InMemoryTransport
from mcp.client.session import ClientSession

from app.mcp.client import FermplotApi
from app.mcp.journal import CommandJournal
from app.mcp.settings import (
    API_ORIGIN,
    API_TOKEN,
    APP_ORIGIN,
    AdapterSettings,
    DelegatedCredential,
    WORKSPACE_ID,
)
from app.mcp.tools import build_server


BACKEND = Path(__file__).resolve().parents[1]


SECRET = "fp_" + "A" * 43


WORKSPACE = UUID("00000000-0000-0000-0000-00000000c0de")


ENVIRONMENT = {
    API_ORIGIN: "https://api.example.test",
    API_TOKEN: SECRET,
    WORKSPACE_ID: str(WORKSPACE),
    APP_ORIGIN: "https://app.example.test",
}


BOARD_ID = UUID("00000000-0000-0000-0000-0000000b0a4d")


RECEIPT = {
    "receipt_id": str(uuid4()),
    "operation": "templates.instantiate",
    "idempotency_key": "draft-0001",
    "status_code": 201,
    "committed_at": "2026-09-06T12:00:00Z",
    "result": {"kind": "board", "id": str(BOARD_ID), "record_revision": "1"},
}


BOARD = {
    "schema_version": 1,
    "board": {"id": str(BOARD_ID), "title": "Titer review", "authorship": "agent"},
    "items": [],
}


ARTIFACT_ID = UUID("00000000-0000-0000-0000-0000000a7f00")


MATERIALIZATION_ID = UUID("00000000-0000-0000-0000-0000000a7f01")


ARTIFACT_RECEIPT = {
    **RECEIPT,
    "operation": "artifacts.create",
    "result": {"kind": "artifact", "id": str(ARTIFACT_ID), "record_revision": "1"},
}


BOARD_RECEIPT = {**RECEIPT, "operation": "boards.create"}


ARTIFACT = {
    "schema_version": 1,
    "artifact": {"id": str(ARTIFACT_ID), "head_materialization_id": str(MATERIALIZATION_ID)},
    "head_version": None,
    "head_materialization": None,
}


NARRATIVE = {
    "kind": "markdown:v1",
    "title": "Notes",
    "blocks": [{"type": "paragraph", "content": [{"type": "text", "value": "Titer rose."}]}],
}


GRID = {
    "title": "Review",
    "mode": "grid",
    "items": [{"item_key": "notes", "artifact_id": str(ARTIFACT_ID)}],
}


BINDINGS = {"run_ids": [str(uuid4())], "metric_id": str(uuid4()), "title": "T", "narrative": "N"}


COMPARISON = "run-comparison:v1"


def _settings(**overrides) -> AdapterSettings:
    return AdapterSettings.from_environment({**ENVIRONMENT, **overrides})


class RecordingApi:
    """A fake API that records every request and answers from a script."""

    def __init__(self, responses):
        self.requests: list[httpx.Request] = []
        self._responses = list(responses)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self._responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _api(*responses, settings: AdapterSettings | None = None):
    recorder = RecordingApi(responses)
    settings = settings or _settings()
    client = httpx.Client(transport=httpx.MockTransport(recorder), base_url=settings.api_origin)
    return FermplotApi(client, settings, DelegatedCredential(SECRET)), recorder, settings


def _journaled(*responses):
    """Return a server over scripted responses with its journal and request recorder."""
    api, recorder, settings = _api(*responses)
    journal = CommandJournal()
    return build_server(api, settings, journal), journal, recorder


def _strip_descriptions(schema):
    if isinstance(schema, dict):
        return {
            key: _strip_descriptions(value)
            for key, value in schema.items()
            if key != "description"
        }
    if isinstance(schema, list):
        return [_strip_descriptions(value) for value in schema]
    return schema


def _refusal(result) -> dict:
    assert result.is_error, result
    text = result.content[0].text
    return json.loads(text.split(": ", 1)[1])


async def _call(server, name, arguments):
    async with InMemoryTransport(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await session.call_tool(name, arguments)
