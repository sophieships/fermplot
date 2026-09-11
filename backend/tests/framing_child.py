"""Script hostile startup or final frames without relying on the production child alarm."""

import json
import os
import signal
import sys
import time
from pathlib import Path

from app.workers.process_identity import process_start_ticks


def main() -> int:
    """Exchange a real identity, or write the selected deliberately incomplete frame."""
    json.loads(sys.stdin.readline())
    signal.alarm(30)
    stage = os.environ["FRAMING_STAGE"]
    mode = os.environ["FRAMING_MODE"]
    if stage == "final":
        print(json.dumps({"pid": os.getpid(), "start_ticks": process_start_ticks(os.getpid())}), flush=True)
        if sys.stdin.readline().strip() != "GO":
            return 1
    Path(os.environ["FRAMING_MARKER"]).write_text(str(os.getpid()))
    if mode == "partial":
        os.write(sys.stdout.fileno(), b"{")
        signal.pause()
    elif mode == "steady":
        while True:
            os.write(sys.stdout.fileno(), b"x")
            time.sleep(0.01)
    elif mode == "oversize":
        limit = 512 if stage == "startup" else 16 * 1024
        os.write(sys.stdout.fileno(), b"x" * (limit + 1) + b"\n")
        signal.pause()
    elif mode == "exit":
        os.write(sys.stdout.fileno(), b"{")
    else:
        raise RuntimeError(f"unknown framing mode {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
