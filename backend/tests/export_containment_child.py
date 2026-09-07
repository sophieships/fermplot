"""Scripted render child for the export containment suite: the real handshake, scripted work.

``EXPORT_CHILD_MODE`` selects the behaviour after GO. Every mode runs under the production
confinement the supervisor applies, so what is proven is the coordinator's control of a
real process tree, not the renderer.
"""

import os
import socket
import subprocess
import sys
from pathlib import Path
import time
from urllib.parse import urlsplit


def _args() -> dict[str, str]:
    argv = sys.argv[1:]
    return {argv[index][2:]: argv[index + 1] for index in range(0, len(argv), 2)}


def _report(**document: object) -> None:
    import json

    sys.stdout.write(json.dumps(document) + "\n")
    sys.stdout.flush()


def _rendered(out: str, content: bytes) -> None:
    with open(out, "wb") as handle:
        handle.write(content)
    _report(outcome="rendered", bytes=len(content), charts=0, echarts="scripted", browser=None)


def main() -> int:
    """Wait for GO, then behave as the selected mode."""
    args = _args()
    if sys.stdin.readline().strip() != "GO":
        return 3
    mode = os.environ["EXPORT_CHILD_MODE"]
    out = args["out"]
    if mode == "render":
        _rendered(out, b"%PDF-1.7\n" + os.environ.get("EXPORT_CHILD_PAYLOAD", "scripted").encode())
        return 0
    if mode == "hang":
        descendant = subprocess.Popen(["sleep", "3600"])
        marker = Path(args["work"], "descendant.pid.tmp")
        marker.write_text(str(descendant.pid))
        marker.rename(marker.with_suffix(""))
        time.sleep(3600)
    if mode == "slow":
        time.sleep(float(os.environ.get("EXPORT_CHILD_SLEEP_SECONDS", "6")))
        _rendered(out, b"%PDF-1.7 late")
        return 0
    if mode == "allocate":
        blocks = []
        while True:
            blocks.append(bytearray(64 * 1024**2))
    if mode == "oversize":
        try:
            with open(out, "wb") as handle:
                for _ in range(65):
                    handle.write(b"\0" * 1024**2)
        except OSError as exc:
            _report(outcome="failed", code="output_too_large", detail=str(exc))
            return 2
        _report(outcome="rendered", bytes=65 * 1024**2, charts=0)
        return 0
    if mode == "network":
        database_url = os.environ["EXPORT_CHILD_DATABASE_URL"]
        url = urlsplit("postgresql://" + database_url.split("@", 1)[1])
        try:
            socket.create_connection((url.hostname, url.port or 5432), timeout=3).close()
            _rendered(out, b"network reachable")
        except OSError as exc:
            _rendered(out, f"network unreachable: {type(exc).__name__}".encode())
        return 0
    raise RuntimeError(f"unknown export child mode {mode}")


if __name__ == "__main__":
    sys.exit(main())
