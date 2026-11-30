"""Concurrent sign-up submits for one address leave one pending request."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AccessRequest
from app.services.access_requests import submit_access_request
from tests.factories.access_requests import mail as mail
from tests.platform_route_support import wait_for_a_lock_waiter

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]

REQUEST_ACCESS = "/api/auth/request-access"
BODY = {"email": "Ada@Example.com ", "display_name": "Ada Lovelace"}


def _pending() -> list[str]:
    with SessionLocal() as db:
        return list(
            db.scalars(select(AccessRequest.email).where(AccessRequest.status == "pending"))
        )


def test_a_submit_racing_an_uncommitted_one_answers_like_a_duplicate(
    requires_postgres, api_client, mail
):
    client = api_client()

    with SessionLocal() as racer, ThreadPoolExecutor(max_workers=1) as pool:
        assert (
            submit_access_request(
                racer, email="ada@example.com", display_name="Ada", organization=None, reason=None
            )
            is not None
        )
        pending = pool.submit(client.post, REQUEST_ACCESS, json=BODY)
        wait_for_a_lock_waiter()
        racer.commit()
        raced = pending.result(timeout=10)

    duplicate = client.post(REQUEST_ACCESS, json=BODY)

    assert (raced.status_code, raced.json()) == (duplicate.status_code, duplicate.json())
    assert (raced.status_code, raced.json()) == (202, {"status": "received"})
    assert _pending() == ["ada@example.com"]
    mail.assert_not_called()
