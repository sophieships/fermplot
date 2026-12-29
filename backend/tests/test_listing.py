"""Cursors keep decoding the bytes earlier releases issued; offset pages keep their key order."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from pydantic import Field, ValidationError
from sqlalchemy import select

from app.api.admission import get_scientific_db
from app.api.endpoints import experiment_response_history
from app.core.listing import CursorInvalid, OffsetPage, decode_cursor, encode_cursor, escape_like
from app.db.database import SessionLocal
from app.models.domain import Run
from tests.factories.access_requests import commit_workspace
from tests.factories.users import commit_membership, commit_user, session_authorization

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
        lifespan=False,
        overrides={
            experiment_response_history._history_visibility: lambda: None,
            get_scientific_db: lambda: None,
        },
    )
    response = client.get(
        path.format(id=IDENTITY),
        params={parameter: offset, "run_id": str(IDENTITY)},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["query", parameter]


@pytest.mark.parametrize("page", [0, 21474837, 461168601842738792])
def test_metric_history_refuses_out_of_range_pages(page, api_client, principal_factory):
    client = api_client(principal=principal_factory("admin"), lifespan=False)
    response = client.get("/api/metrics/glucose/history", params={"page": page, "page_size": 100})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "page"]


@pytest.mark.integration
@pytest.mark.parametrize(("offset", "rows"), [(0, 1), (2147483647, 0)])
def test_metric_listing_accepts_offset_boundaries(
    requires_postgres, offset, rows, api_client, principal_factory
):
    client = api_client(principal=principal_factory("admin"), lifespan=False)
    response = client.get("/api/metrics", params={"offset": offset, "limit": 1})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["offset"], len(body["metrics"])) == (offset, rows)
    assert body["total"] > 1


@pytest.mark.integration
@pytest.mark.parametrize("page", [1, 21474836])
def test_metric_history_accepts_page_boundaries(
    requires_postgres, page, api_client, principal_factory
):
    client = api_client(principal=principal_factory("admin"), lifespan=False)
    response = client.get("/api/metrics/glucose/history", params={"page": page, "page_size": 100})

    assert (response.status_code, response.json()) == (200, [])


@pytest.mark.core
@pytest.mark.integration
def test_offset_pages_cover_one_workspace_once_and_never_another(requires_postgres, api_client):
    viewer = commit_user("viewer@example.com")
    lab, annex = commit_workspace("lab", "Lab"), commit_workspace("annex", "Annex")
    commit_membership(viewer, lab, "viewer")
    with SessionLocal() as db:
        db.add_all(
            Run(workspace_id=workspace, name=f"Run {index}")
            for workspace in (lab, annex)
            for index in range(5)
        )
        db.commit()
        own = {str(run_id) for run_id in db.scalars(select(Run.id).where(Run.workspace_id == lab))}
    client = api_client()
    headers = {"Authorization": session_authorization(viewer), "X-Workspace-ID": str(lab)}

    pages = [
        client.get("/api/runs", params={"limit": 2, "offset": offset}, headers=headers).json()
        for offset in (0, 2, 4, 6)
    ]
    hidden = client.get("/api/runs", headers={**headers, "X-Workspace-ID": str(annex)})

    assert [(page["total"], len(page["runs"])) for page in pages] == [
        (5, 2),
        (5, 2),
        (5, 1),
        (5, 0),
    ]
    assert {run["id"] for page in pages for run in page["runs"]} == own
    assert (hidden.status_code, hidden.json()) == (
        404,
        {"detail": {"code": "workspace_not_found"}},
    )
