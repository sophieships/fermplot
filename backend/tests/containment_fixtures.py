"""Shared Linux identity and polling helpers for containment tests."""

import time

import pytest

from app.workers.process_identity import ChildHandle, require_linux_pidfd


@pytest.fixture(autouse=True)
def linux_only():
    require_linux_pidfd()


def _wait(predicate, *, timeout: float = 30.0, interval: float = 0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition not reached in time")


def _alive(pid: int, start_ticks: int) -> bool:
    handle = ChildHandle.open(pid, start_ticks)
    if handle is None:
        return False
    try:
        return not handle.wait_exit(0)
    finally:
        handle.close()
