"""``python -m app.mcp``: serve the thirteen tools over stdio for one delegated session."""

from __future__ import annotations

import logging
import os
import sys

import anyio

from app.mcp.client import FermplotApi, http_client
from app.mcp.settings import (
    AdapterConfigurationError,
    AdapterSettings,
    DelegatedCredential,
)
from app.mcp.tools import build_server


def main() -> int:
    """Run the stdio server; stdout is the protocol channel, so logs go to stderr."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    try:
        settings = AdapterSettings.from_environment(os.environ)
        credential = DelegatedCredential.from_environment(os.environ)
    except AdapterConfigurationError as exc:
        print(f"fermplot mcp: {exc}", file=sys.stderr)
        return 2
    with http_client(settings) as client:
        server = build_server(FermplotApi(client, settings, credential), settings)
        anyio.run(server.run_stdio_async)
    return 0


if __name__ == "__main__":
    sys.exit(main())
