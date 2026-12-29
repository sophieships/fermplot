"""Generate the MCP tool schema fixture under ``docs/contracts/mcp/``.

``python -m app.mcp.guide <directory>`` rewrites ``tools.json``; a unit test holds the
committed copy to the current tool definitions.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

import anyio
import httpx2 as httpx

from app.mcp import ADAPTER_NAME, ADAPTER_VERSION
from app.mcp.client import ROUTES, FermplotApi
from app.mcp.settings import AdapterSettings, DelegatedCredential
from app.mcp.tools import SDK_PROTOCOL_VERSION, SDK_VERSION, TOOL_ROUTES, build_server

TOOLS_FILE = "tools.json"
PLACEHOLDER = AdapterSettings(
    api_origin="http://localhost:8000",
    workspace_id=UUID(int=0),
    app_origin="http://localhost:3000",
)


def _tool_definitions() -> list[dict[str, Any]]:
    client = httpx.Client(base_url=PLACEHOLDER.api_origin)
    credential = DelegatedCredential("fp_" + "0" * 43)
    server = build_server(FermplotApi(client, PLACEHOLDER, credential), PLACEHOLDER)
    tools = anyio.run(server.list_tools)
    return [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools]


def tool_manifest() -> dict[str, Any]:
    """Return the JSON fixture: pinned versions, every route and every tool definition."""
    return {
        "adapter": {
            "name": ADAPTER_NAME,
            "version": ADAPTER_VERSION,
            "sdk": {"package": "mcp", "version": SDK_VERSION},
            "sdk_protocol_version": SDK_PROTOCOL_VERSION,
            "transport": "stdio",
        },
        "routes": [
            {"operation": route.operation, "scopes": list(route.scopes)} for route in ROUTES
        ],
        "tool_routes": {
            name: [route.operation for route in routes] for name, routes in TOOL_ROUTES.items()
        },
        "tools": _tool_definitions(),
    }


def render_manifest(manifest: dict[str, Any]) -> str:
    """Render the manifest as the committed JSON fixture."""
    return json.dumps(manifest, indent=2, sort_keys=True) + "\n"


def write_fixtures(directory: Path) -> None:
    """Write the tool manifest into the given directory."""
    manifest = tool_manifest()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / TOOLS_FILE).write_text(render_manifest(manifest))


if __name__ == "__main__":
    write_fixtures(Path(sys.argv[1]))
