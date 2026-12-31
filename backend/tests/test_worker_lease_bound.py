"""The worker refuses a lease that a publication and one heartbeat could outlast."""

from unittest.mock import MagicMock

import pytest

from app.workers import __main__ as workers
from app.workers.response_policy import PUBLICATION_BUDGET_MS

HEARTBEAT_SECONDS = 15
BOUND_SECONDS = PUBLICATION_BUDGET_MS // 1000 + HEARTBEAT_SECONDS


class _Started(Exception):
    pass


@pytest.fixture
def start(monkeypatch, restored_logging):
    engine = MagicMock(side_effect=_Started)
    monkeypatch.setattr(workers.threading, "excepthook", workers.threading.excepthook)
    monkeypatch.setattr(workers.signal, "signal", MagicMock())
    monkeypatch.setattr(workers, "create_worker_engine", engine)

    def start(lease_seconds: int) -> None:
        monkeypatch.setenv("RESPONSE_JOB_LEASE_SECONDS", str(lease_seconds))
        monkeypatch.setenv("RESPONSE_HEARTBEAT_SECONDS", str(HEARTBEAT_SECONDS))
        workers.main()

    start.engine = engine
    return start


@pytest.mark.parametrize("lease_seconds", [HEARTBEAT_SECONDS, BOUND_SECONDS])
def test_a_lease_no_longer_than_a_publication_and_a_heartbeat_refuses_to_start(
    start, lease_seconds
):
    with pytest.raises(RuntimeError) as refused:
        start(lease_seconds)
    assert f"RESPONSE_JOB_LEASE_SECONDS {lease_seconds}" in str(refused.value)
    assert f"{PUBLICATION_BUDGET_MS // 1000} s" in str(refused.value)
    assert f"RESPONSE_HEARTBEAT_SECONDS {HEARTBEAT_SECONDS}" in str(refused.value)
    assert not start.engine.called


def test_a_lease_longer_than_a_publication_and_a_heartbeat_starts(start):
    with pytest.raises(_Started):
        start(BOUND_SECONDS + 1)
