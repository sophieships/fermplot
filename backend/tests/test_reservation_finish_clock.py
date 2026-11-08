"""A scalar storage reservation is finished on the database clock, not the application's."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ScientificStorageReservation
from app.services import retained_execution, retained_storage
from app.services.retained_storage import RetainedStorageError
from app.workers import response_child
from tests.response_fixtures import database_clock, skewed_application_clock
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_response_history import _admit, _execute
from tests.test_response_history import history_fixture as history_fixture

pytestmark = [pytest.mark.core, pytest.mark.integration]


def _reservation(fixture, claimed) -> ScientificStorageReservation:
    with Session(fixture.engine) as db:
        return db.scalar(select(ScientificStorageReservation).where(
            ScientificStorageReservation.attempt_id == claimed.attempt_id,
        ))


def _refuse_publication(*args, **kwargs):
    raise RetainedStorageError("retained_snapshot_timeout")


@pytest.mark.parametrize("refused", [False, True], ids=["published", "abandoned"])
def test_a_finished_reservation_carries_the_database_clock(history_fixture, monkeypatch, refused):
    fixture = history_fixture
    if refused:
        monkeypatch.setattr(response_child, "begin_retained_publication", _refuse_publication)
    _admit(fixture)
    before = database_clock(fixture.engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch, retained_storage, retained_execution)
        _, claimed = _execute(fixture)
    after = database_clock(fixture.engine)

    reservation = _reservation(fixture, claimed)
    assert reservation.state == ("abandoned" if refused else "published")
    assert before <= reservation.finished_at <= after
