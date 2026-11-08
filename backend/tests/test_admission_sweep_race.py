"""The admission sweep survives a preview release that commits in the middle of it."""

from datetime import timedelta

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session

from app.models.domain import ScientificPreparationAdmission, ScientificPreviewAttempt
from app.services.scientific_admission import expire_preparations
from app.workers.preview_control import finalize_preview
from tests.preview_fixtures import _admit, _claim_with_backend
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


@pytest.fixture
def sweeper(guarded_database):
    engine = create_engine(guarded_database.database_url)
    yield engine
    engine.dispose()


def _release(engine) -> None:
    with Session(engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
        assert finalize_preview(
            db, preview_id=preview.id, token=preview.token, code="prepared", payload=None,
            exit_confirmed=True, backend_confirmed=True,
        ) == "prepared"
        db.commit()


def _count(engine, model) -> int:
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(model))


def test_a_release_between_the_preview_and_admission_deletes_keeps_the_sweep_valid(
    previewable, sweeper
):
    _admit(previewable, 1, age=timedelta(seconds=1000))
    with Session(previewable.engine) as db:
        _claim_with_backend(db)
        db.commit()
    released = []

    def release_after_preview_delete(_conn, _cursor, statement, *_):
        if statement.startswith("DELETE FROM scientific_preview_attempts") and not released:
            released.append(True)
            _release(previewable.engine)

    event.listen(sweeper, "after_cursor_execute", release_after_preview_delete)
    with Session(sweeper) as db:
        assert expire_preparations(db) == 0
        db.commit()
    event.remove(sweeper, "after_cursor_execute", release_after_preview_delete)
    assert released == [True]

    with Session(sweeper) as db:
        assert expire_preparations(db) == 1
        db.commit()
    assert _count(sweeper, ScientificPreviewAttempt) == 0
    assert _count(sweeper, ScientificPreparationAdmission) == 0
