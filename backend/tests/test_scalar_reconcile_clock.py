"""Scalar reconciliation removes row-less chunk files whatever their mtime says."""

import os
import time

import pytest

from tests.test_response_history import _admit
from tests.test_response_history import history_fixture as history_fixture
from tests.test_scalar_reservation_release import (
    _ledger,
    _reconcile_now,
    interrupt_install,
)
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = [pytest.mark.core, pytest.mark.integration]


def test_a_file_whose_host_clock_runs_ahead_is_removed_before_the_charge_is_released(
    history_fixture, monkeypatch
):
    fixture = history_fixture
    before = _ledger(fixture)
    _admit(fixture)
    interrupted = interrupt_install(fixture, monkeypatch)
    _admit(fixture, manual=True)
    assert interrupt_install(fixture, monkeypatch) == interrupted
    os.utime(interrupted, (time.time() + 3600,) * 2)

    first, second = _reconcile_now(fixture)

    assert first.removed_paths == (str(interrupted.relative_to(fixture.root)),)
    assert (first.outcome, second.outcome, second.removed_paths) == ("abandoned", "abandoned", ())
    assert not interrupted.exists()
    assert _ledger(fixture) == before
