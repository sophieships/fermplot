"""Delegated credential liveness is one predicate on the database clock, at every check."""

from __future__ import annotations

import pytest

from tests.delegated_fixtures import (
    HUMAN,
    _bearer,
    seed_credential,
)
from tests.delegated_fixtures import (
    delegated as delegated,
)

pytestmark = [pytest.mark.core, pytest.mark.integration]


def test_a_delegation_lapsed_on_the_database_clock_is_refused_and_listed_expired(delegated):
    client, engine = delegated
    secret, credential = seed_credential(engine, "statement_timestamp() + interval '1 millisecond'")

    refused = client.get("/api/runs", headers=_bearer(secret))
    listed = client.get("/api/api-tokens", headers=HUMAN)

    assert refused.status_code == 401
    assert refused.json()["detail"] == {"code": "invalid_token"}
    statuses = {row["id"]: row["status"] for row in listed.json()["credentials"]}
    assert statuses[credential["id"]] == "expired"
