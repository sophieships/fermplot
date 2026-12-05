"""Run list and facet filters refuse invalid combinations with a coded 422 that says why."""

from time import monotonic
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

REFUSALS = [
    (
        "unassigned=true&experiment_id=00000000-0000-0000-0000-000000000001",
        "unassigned cannot be combined with experiment_id",
    ),
    ("started_after=last-tuesday", "started_after must be an ISO 8601 date or datetime"),
    ("started_before=2024-13-01", "started_before must be an ISO 8601 date or datetime"),
    (
        "started_after=2024-07-02&started_before=2024-07-01",
        "started_after must be earlier than started_before",
    ),
    ("tag=%20", "tag values cannot be empty"),
    ("scale_l_min=inf", "scale_l bounds must be finite"),
    ("scale_l_min=5&scale_l_max=2", "scale_l_min must be less than or equal to scale_l_max"),
]


@pytest.mark.parametrize("path", ["/api/runs", "/api/runs/facets"])
@pytest.mark.parametrize(("query", "detail"), REFUSALS)
def test_run_discovery_refuses_invalid_filters(path, query, detail, api_client, principal_factory):
    db = MagicMock()
    client = api_client(
        principal=principal_factory(display_name="test"),
        authorization=principal_factory("viewer", display_name="test"),
        db=db,
        scientific_db=db,
    )

    response = client.get(f"{path}?{query}")

    assert (response.status_code, response.json()) == (
        422,
        {"detail": {"code": "invalid_run_filter", "message": detail}},
    )
    db.query.assert_not_called()


def test_list_runs_validates_repeated_ids_within_one_second(api_client, principal_factory):
    db = MagicMock()
    client = api_client(authorization=principal_factory("viewer"), db=db)
    ids = [str(uuid4()) for _ in range(199)] + ["invalid"]

    started = monotonic()
    response = client.get("/api/runs", params={"ids": ids})
    elapsed = monotonic() - started

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "ids", 199]
    assert elapsed < 1
    db.query.assert_not_called()
