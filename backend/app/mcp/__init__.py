"""Local stdio MCP adapter: nineteen curated tools over the delegated HTTP API.

This package imports nothing from the API runtime (no models, no database, no auth), so
it starts on a scientist's machine with only an origin, a delegated credential and a
workspace in the environment.
"""

ADAPTER_NAME = "fermplot-local-mcp"
ADAPTER_VERSION = "1.2.0"
