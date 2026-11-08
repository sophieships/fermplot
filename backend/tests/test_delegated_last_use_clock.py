"""A delegated credential's last-use mark is written and spaced on the database clock."""

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import delegated_credentials
from app.models.domain import DelegatedCredentialUsage
from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.response_fixtures import database_clock, skewed_application_clock

pytestmark = [pytest.mark.core, pytest.mark.integration]


def _last_used(engine):
    with Session(engine) as db:
        return db.query(DelegatedCredentialUsage.last_used_at).scalar()


def test_the_last_use_mark_follows_the_database_clock(delegated, monkeypatch):
    client, engine = delegated
    monkeypatch.setenv("DELEGATED_LAST_USE_INTERVAL_SECONDS", "3600")
    secret, _ = _mint(client)
    skewed_application_clock(monkeypatch, delegated_credentials)

    before = database_clock(engine)
    assert client.get("/api/runs", headers=_bearer(secret)).status_code == 200
    after = database_clock(engine)
    assert before <= _last_used(engine) <= after

    with Session(engine) as db:
        db.execute(text(
            "UPDATE delegated_credential_usage"
            " SET last_used_at = clock_timestamp() - interval '30 minutes'"
        ))
        db.commit()
    marked = _last_used(engine)
    assert client.get("/api/runs", headers=_bearer(secret)).status_code == 200
    assert _last_used(engine) == marked
