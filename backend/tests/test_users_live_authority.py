"""Platform administration through the development persona."""

import pytest
from fastapi.testclient import TestClient

from app.db.database import SessionLocal
from app.db.seeds.runner import seed_development
from app.main import app
from tests.factories.access_requests import admin as admin
from tests.factories.access_requests import mail as mail
from tests.factories.users import (
    USERS,
    new_account,
    user_path,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.core,
    pytest.mark.usefixtures("jwt_session_mode"),
]


def test_development_persona_can_write_with_auth_disabled(requires_postgres, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    with SessionLocal() as db:
        seed_development(db)
        db.commit()

    with TestClient(app) as client:
        created = client.post(
            USERS, json=new_account(), headers={"X-Dev-Persona": "workspace-administrator"}
        )
        renamed = client.patch(
            user_path(created.json()["id"]),
            json={"display_name": "Renamed"},
            headers={"X-Dev-Persona": "workspace-administrator"},
        )

    assert created.status_code == 201, created.text
    assert renamed.status_code == 200, renamed.text
