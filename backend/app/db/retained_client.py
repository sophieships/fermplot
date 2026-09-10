"""Fixed PostgreSQL client requests over an operator launcher's private stdio pipe."""

import json
import os
import select
import sys
from pathlib import Path
from time import monotonic
from uuid import uuid4

PREFIX = "FERMPLOT_RETAINED_CLIENT "
EVIDENCE_ROOT = Path("/evidence")
MAX_MESSAGE_BYTES = 8192
MAX_WINDOW_SECONDS = 24 * 3600


class RetainedClientError(RuntimeError):
    """The operator launcher disconnected, failed a client, or exceeded its deadline."""


def evidence_key(path: Path) -> str:
    """Return a confined key for the shared private evidence mount."""
    resolved = path.resolve(strict=True)
    return resolved.relative_to(EVIDENCE_ROOT).as_posix()


def request_client(action: str, *, directory: Path, deadline: float, snapshot: str = "") -> None:
    """Keep the caller's snapshot alive until the fixed host client acknowledges success."""
    if action not in {"dump", "list", "restore"}:
        raise ValueError("unsupported retained client action")
    request_id = str(uuid4())
    payload = {
        "id": request_id,
        "action": action,
        "directory": evidence_key(directory),
        "snapshot": snapshot,
    }
    print(PREFIX + json.dumps(payload, sort_keys=True), flush=True)
    reply = b""
    while not reply.endswith(b"\n"):
        remaining = deadline - monotonic()
        if remaining <= 0 or not select.select([sys.stdin], [], [], remaining)[0]:
            raise RetainedClientError("retained client deadline expired")
        chunk = os.read(sys.stdin.fileno(), MAX_MESSAGE_BYTES + 1 - len(reply))
        reply += chunk
        if not chunk or len(reply) > MAX_MESSAGE_BYTES:
            raise RetainedClientError("retained client pipe closed or malformed")
    response = json.loads(reply)
    if response != {"id": request_id, "ok": True}:
        raise RetainedClientError("retained client did not acknowledge success")
