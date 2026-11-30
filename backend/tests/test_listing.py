"""Cursors keep decoding the bytes earlier releases issued; offset pages keep their key order."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from pydantic import Field, ValidationError

from app.api.endpoints import experiment_response_history
from app.core.listing import CursorInvalid, OffsetPage, decode_cursor, encode_cursor, escape_like
from tests.db_doubles import FakeLookupDB, FakeQuery

ISSUED = "YXJ0aWZhY3RzOmFsbHwyMDI2LTEwLTIyVDA5OjMwOjAwLjEyMzQ1NiswMDowMHw2ZjFjMmE0ZS0wYjdkLTRjMWUtOWE1NS0zZDJmOGU3YjZjMTA"
MOMENT = datetime(2026, 10, 22, 9, 30, 0, 123456, tzinfo=UTC)
IDENTITY = UUID("6f1c2a4e-0b7d-4c1e-9a55-3d2f8e7b6c10")


def test_a_previously_issued_cursor_decodes_to_its_row_key():
    assert decode_cursor("artifacts:all", ISSUED) == (MOMENT, IDENTITY)


def test_encoding_reproduces_the_issued_bytes():
    assert encode_cursor("artifacts:all", MOMENT, IDENTITY) == ISSUED


@pytest.mark.parametrize("cursor", [ISSUED, "not-a-cursor", "", "%%%"])
def test_a_foreign_or_malformed_cursor_is_refused_as_invalid(cursor):
    with pytest.raises(CursorInvalid) as refused:
        decode_cursor("artifacts:active", cursor)
    assert refused.value.status == 422
    assert refused.value.detail == {"code": "invalid_cursor"}


def test_escaped_text_carries_every_wildcard_and_the_escape_as_a_literal():
    assert escape_like("a\\b%c_d") == "a\\\\b\\%c\\_d"


class _Rows(OffsetPage):
    """Rows first, the window after them, then the flag."""

    paging_after = "rows"
    rows: list[int]
    limit: int = Field(ge=1, le=10)
    has_more: bool


def test_an_offset_page_puts_the_window_after_the_named_field():
    page = _Rows(rows=[7], total=1, limit=10, offset=0, has_more=False)

    assert page.model_dump_json() == (
        '{"rows":[7],"total":1,"limit":10,"offset":0,"has_more":false}'
    )
    assert _Rows.model_json_schema()["required"] == ["rows", "total", "limit", "offset", "has_more"]


def test_an_offset_page_keeps_the_bounds_its_subclass_states():
    with pytest.raises(ValidationError):
        _Rows(rows=[], total=0, limit=11, offset=0, has_more=False)


@pytest.mark.core
@pytest.mark.parametrize(
    "path,parameter",
    [
        ("/api/analysis-runs", "offset"),
        ("/api/audit-logs", "offset"),
        ("/api/workspace-audit-logs", "offset"),
        ("/api/experiments", "offset"),
        ("/api/experiments/facets", "offset"),
        ("/api/experiments/owners", "offset"),
        ("/api/experiments/{id}/activity", "offset"),
        ("/api/experiments/{id}/conditions", "offset"),
        ("/api/experiments/{id}/design-units", "offset"),
        ("/api/experiments/{id}/factors", "offset"),
        ("/api/experiments/{id}/export", "offset"),
        ("/api/experiments/{id}/completion-snapshots", "offset"),
        ("/api/experiments/{id}/completion-snapshots/{id}", "pin_offset"),
        ("/api/experiments/{id}/reference-runs", "offset"),
        ("/api/experiments/{id}/responses", "offset"),
        ("/api/experiments/{id}/response-jobs", "offset"),
        ("/api/experiments/{id}/matrix", "offset"),
        ("/api/experiments/{id}/summary", "offset"),
        ("/api/experiments/{id}/responses/{id}/history", "offset"),
        ("/api/experiments/{id}/response-input-runs", "offset"),
        ("/api/experiments/{id}/response-input-runs/{id}/acquisitions", "offset"),
        ("/api/experiments/{id}/response-input-runs/{id}/events", "offset"),
        ("/api/experiments/{id}/response-input-runs/{id}/phases", "offset"),
        ("/api/runs", "offset"),
        ("/api/runs/{id}/acquisitions", "offset"),
        ("/api/runs/{id}/curation-actions", "offset"),
        ("/api/runs/{id}/metric-mappings", "offset"),
        ("/api/data-sources/{id}/metric-mappings", "offset"),
        ("/api/ingestions", "offset"),
        ("/api/metrics", "offset"),
        ("/api/runs/{id}/samples", "offset"),
        ("/api/runs/{id}/assay-results", "offset"),
        ("/api/samples/{id}/assay-results", "offset"),
    ],
)
@pytest.mark.parametrize("offset", [-1, 2147483648, 9223372036854775808])
def test_list_routes_refuse_out_of_range_offsets(
    path, parameter, offset, api_client, principal_factory
):
    actor = principal_factory("admin", workspace_id=IDENTITY, platform_roles=["admin"])
    client = api_client(
        principal=actor,
        authorization=actor,
        db=object(),
        scientific_db=object(),
        lifespan=False,
        overrides={experiment_response_history._history_visibility: lambda: None},
    )
    response = client.get(
        path.format(id=IDENTITY),
        params={parameter: offset, "run_id": str(IDENTITY)},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["query", parameter]


@pytest.mark.core
@pytest.mark.parametrize("page", [0, 21474837, 461168601842738792])
def test_metric_history_refuses_out_of_range_pages(page, api_client, principal_factory):
    client = api_client(principal=principal_factory("admin"), db=object(), lifespan=False)
    response = client.get("/api/metrics/glucose/history", params={"page": page, "page_size": 100})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "page"]


@pytest.mark.parametrize("offset", [0, 2147483647])
def test_metric_listing_accepts_offset_boundaries(offset, api_client, principal_factory):
    client = api_client(principal=principal_factory("admin"), db=FakeLookupDB(), lifespan=False)
    response = client.get("/api/metrics", params={"offset": offset})

    assert response.status_code == 200
    assert response.json()["offset"] == offset


@pytest.mark.parametrize("page", [1, 21474836])
def test_metric_history_accepts_page_boundaries(page, api_client, principal_factory):
    db = Mock()
    db.query.side_effect = [FakeQuery(first=SimpleNamespace(id=IDENTITY)), FakeQuery()]
    client = api_client(principal=principal_factory("admin"), db=db, lifespan=False)
    response = client.get("/api/metrics/glucose/history", params={"page": page, "page_size": 100})

    assert response.status_code == 200
    assert response.json() == []
