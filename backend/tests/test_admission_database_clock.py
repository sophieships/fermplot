"""Preparation admissions take their deadlines from the database clock."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import ScientificPreparationAdmission
from app.services import scientific_admission
from app.services.scientific_admission import (
    admit_preparation,
    expire_preparations,
    finish_preparation,
)
from tests.preview_fixtures import _age_admissions

pytestmark = [pytest.mark.core, pytest.mark.integration]

LAG = timedelta(hours=1)


def _lagging():
    return utc_now() - LAG


@pytest.fixture
def engine(guarded_database):
    engine = create_engine(guarded_database.database_url)
    yield engine
    engine.dispose()


def _admit(engine):
    with Session(engine) as db:
        token = admit_preparation(
            db, workspace_id=LEGACY_QUARANTINE_ID, principal_id=uuid4(), ttl_seconds=600
        ).token
        db.commit()
    return token


def _admissions(engine) -> int:
    with Session(engine) as db:
        return db.scalar(select(func.count(ScientificPreparationAdmission.id)))


def test_an_admission_made_while_the_application_clock_lags_keeps_its_slot(
    engine, monkeypatch
):
    with monkeypatch.context() as patch:
        patch.setattr(scientific_admission, "utc_now", _lagging, raising=False)
        _admit(engine)

    with Session(engine) as db:
        assert expire_preparations(db) == 0
        db.commit()

    assert _admissions(engine) == 1


def test_an_admission_past_its_database_expiry_is_swept_while_the_application_clock_lags(
    engine, monkeypatch
):
    _admit(engine)
    with Session(engine) as db:
        _age_admissions(db)
        db.commit()
    monkeypatch.setattr(scientific_admission, "utc_now", _lagging, raising=False)

    with Session(engine) as db:
        assert expire_preparations(db) == 1
        db.commit()

    assert _admissions(engine) == 0


def test_an_admission_released_while_the_application_clock_lags_is_finished(
    engine, monkeypatch
):
    token = _admit(engine)
    monkeypatch.setattr(scientific_admission, "utc_now", _lagging, raising=False)

    with Session(engine) as db:
        assert finish_preparation(db, token) is True
        db.commit()

    with Session(engine) as db:
        assert db.scalar(
            select(ScientificPreparationAdmission.finished_at).where(
                ScientificPreparationAdmission.token == token
            )
        ) is not None
