"""A screening preview's expiry is judged on the database clock."""

from datetime import datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.domain import ScreeningImportBatch
from app.services import screening_imports
from app.services.screening_imports import PREVIEW_TTL
from tests.response_fixtures import database_clock
from tests.screening_fixtures import _commit, single_well_preview
from tests.screening_fixtures import screening as screening

pytestmark = [pytest.mark.core, pytest.mark.integration]


class _LaggingDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) - timedelta(hours=2)


def test_a_preview_expired_on_the_database_clock_is_refused_by_a_lagging_host(
    screening, monkeypatch
):
    client, engine, _ = screening
    body = single_well_preview(screening)
    with Session(engine) as db:
        db.execute(
            text(
                "UPDATE screening_import_batches"
                " SET expires_at = clock_timestamp() - interval '1 minute' WHERE id = :id"
            ),
            {"id": UUID(body["batch_id"])},
        )
        db.commit()
    monkeypatch.setattr(screening_imports, "datetime", _LaggingDatetime)

    refused = _commit(client, body)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "screening_preview_expired"


def test_a_preview_expires_a_ttl_after_the_database_clock(screening, monkeypatch):
    client, engine, _ = screening
    monkeypatch.setattr(screening_imports, "datetime", _LaggingDatetime)
    before = database_clock(engine)
    body = single_well_preview(screening)
    after = database_clock(engine)

    with Session(engine) as db:
        batch = db.get_one(ScreeningImportBatch, UUID(body["batch_id"]))
    assert before + PREVIEW_TTL <= batch.expires_at <= after + PREVIEW_TTL
