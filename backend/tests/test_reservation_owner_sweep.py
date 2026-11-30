"""The worker's reservation sweep settles a reservation whose release failed."""

import logging
from datetime import timedelta
from threading import Event

import pytest

from app.services import reservation_sweep
from app.services.retained_storage import RetainedStorageError
from app.workers import response_control
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_response_history import _admit, _execute
from tests.test_response_history import history_fixture as history_fixture
from tests.test_scalar_reservation_release import (
    _fail_publication,
    _ledger,
    _reservation,
)

pytestmark = pytest.mark.integration


class _OnePass(Event):
    def wait(self, timeout=None):
        self.set()
        return True


def test_the_next_sweep_settles_a_reservation_left_active_by_a_failed_release(
    history_fixture, monkeypatch, caplog
):
    fixture = history_fixture
    reserved, budget_reserved, accounted = _ledger(fixture)
    _fail_publication(monkeypatch)

    def release_fails(*args, **kwargs):
        raise RetainedStorageError("retained_storage_busy")

    monkeypatch.setattr(response_control, "abandon_scientific_reservation", release_fails)
    _admit(fixture)
    _, claim = _execute(fixture)
    reservation_id, state, charged = _reservation(fixture, claim)
    assert state == "active"
    assert _ledger(fixture)[0] > reserved
    caplog.set_level(logging.INFO, logger=reservation_sweep.__name__)

    reservation_sweep.run_until_stopped(
        fixture.engine,
        _OnePass(),
        storage_root=fixture.root,
        interval_seconds=3600,
        older_than=timedelta(0),
    )

    assert _reservation(fixture, claim)[1] == "abandoned"
    assert _ledger(fixture) == (reserved, budget_reserved, accounted + charged)
    assert f"scalar reservation {reservation_id} abandoned" in caplog.text


def test_the_sweep_leaves_a_reservation_younger_than_its_age_alone(history_fixture, monkeypatch):
    fixture = history_fixture
    _fail_publication(monkeypatch)
    monkeypatch.setattr(response_control, "abandon_scientific_reservation", lambda *a, **k: None)
    _admit(fixture)
    _, claim = _execute(fixture)
    leaked = _ledger(fixture)

    reservation_sweep.run_until_stopped(
        fixture.engine,
        _OnePass(),
        storage_root=fixture.root,
        interval_seconds=3600,
        older_than=timedelta(hours=1),
    )

    assert _reservation(fixture, claim)[1] == "active"
    assert _ledger(fixture) == leaked
