"""List status filters refuse a value their state machine does not declare."""

from unittest.mock import MagicMock
from uuid import UUID

import pytest

RUN_ID = UUID("00000000-0000-4000-8000-000000000001")


@pytest.mark.parametrize(
    ("path", "undeclared"),
    [
        ("/api/ingestions", "bogus"),
        (f"/api/runs/{RUN_ID}/ingestions", "bogus"),
        ("/api/runs", "failed"),
        ("/api/runs/facets", "aborted"),
    ],
)
def test_an_undeclared_status_is_refused(path, undeclared, api_client, principal_factory):
    db = MagicMock()
    client = api_client(
        principal=principal_factory(display_name="test"),
        authorization=principal_factory("viewer", display_name="test"),
        db=db,
        scientific_db=db,
    )

    response = client.get(path, params={"status": ["completed", undeclared]})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "status", 1]
    db.query.assert_not_called()
