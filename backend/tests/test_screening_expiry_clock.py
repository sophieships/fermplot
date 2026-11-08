"""A screening preview's expiry is judged on the database clock."""

from datetime import datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services import screening_imports
from tests.screening_fixtures import _commit, _mapping, _preview, _study
from tests.screening_fixtures import screening as screening

pytestmark = pytest.mark.integration


class _LaggingDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) - timedelta(hours=2)


def test_a_preview_expired_on_the_database_clock_is_refused_by_a_lagging_host(
    screening, monkeypatch
):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    body = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    ).json()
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
