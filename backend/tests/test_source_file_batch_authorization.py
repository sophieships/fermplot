"""Access control for source-file batch routes."""

import json
from uuid import uuid4

import pytest

from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated

pytestmark = pytest.mark.integration


def test_the_batch_routes_are_denied_to_a_delegated_credential(delegated):
    client, _ = delegated
    secret, _ = _mint(client)
    headers = _bearer(secret)
    batch = uuid4()

    for method, path, body in (
        (
            "POST",
            "/api/source-file-batches",
            {"source_profile_revision_id": str(batch), "rows": []},
        ),
        ("POST", f"/api/source-file-batches/{batch}/ingest", None),
        ("GET", f"/api/source-file-batches/{batch}", None),
    ):
        denied = client.request(
            method,
            path,
            headers={**headers, "Content-Type": "application/json", "Idempotency-Key": "k"},
            content=None if body is None else json.dumps(body),
        )
        assert denied.status_code == 403, path
        assert denied.json()["detail"] == {"code": "delegated_route_denied"}, path
