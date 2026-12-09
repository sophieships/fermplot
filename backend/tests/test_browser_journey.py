"""Tests for stopping the browser journey's Playwright runner."""

import os
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]

# Like the Playwright runner: a detached server that only a SIGINT handler stops.
RUNNER = """
import os, signal, subprocess, sys, time
server = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
def stop(*_):
    os.killpg(server.pid, signal.SIGKILL)
    server.wait()
    sys.exit(130)
signal.signal(signal.SIGINT, stop)
print(server.pid, flush=True)
time.sleep(60)
"""

WRAPPER = """
import sys
from tests.browser_journey import run_playwright
sys.exit(run_playwright([sys.executable, "-c", sys.argv[1]]))
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize(
    ("signum", "whole_group"),
    [
        (signal.SIGTERM, True),
        (signal.SIGTERM, False),
        (signal.SIGINT, True),
        (signal.SIGINT, False),
    ],
)
def test_signal_stops_the_runners_detached_server(signum, whole_group):
    wrapper = subprocess.Popen(
        [sys.executable, "-c", WRAPPER, RUNNER],
        cwd=BACKEND_ROOT,
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    assert wrapper.stdout is not None
    server = None
    try:
        assert select.select([wrapper.stdout], [], [], 10)[0], "runner did not start"
        server = int(wrapper.stdout.readline())
        if whole_group:
            os.killpg(wrapper.pid, signum)
        else:
            wrapper.send_signal(signum)
        assert wrapper.wait(timeout=10) != 0
        deadline = time.monotonic() + 5
        while _alive(server) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _alive(server)
    finally:
        if server is not None and _alive(server):
            os.killpg(server, signal.SIGKILL)
        wrapper.kill()
        wrapper.communicate()
