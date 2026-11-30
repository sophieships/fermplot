"""A delegated credential opens no route, global ones included, outside its live workspace grant."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated

pytestmark = pytest.mark.integration

CATALOGUE = "/api/metrics"


def _assert_hidden(response) -> None:
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "workspace_not_found"}}
    assert response.headers["Cache-Control"] == "private, no-store"


def test_the_global_catalogue_is_hidden_once_the_granted_workspace_is_archived(delegated):
    client, engine = delegated
    secret, _ = _mint(client)
    assert client.get(CATALOGUE, headers=_bearer(secret)).status_code == 200
    with Session(engine) as db:
        db.execute(
            text("UPDATE workspaces SET status = 'archived' WHERE id = :id"),
            {"id": DEVELOPMENT_SANDBOX_ID},
        )
        db.commit()

    _assert_hidden(client.get(CATALOGUE, headers=_bearer(secret)))


def test_the_global_catalogue_is_hidden_from_a_foreign_workspace_selection(delegated):
    client, _ = delegated
    secret, _ = _mint(client)

    _assert_hidden(client.get(CATALOGUE, headers=_bearer(secret, str(COMPANY_HISTORY_ID))))
