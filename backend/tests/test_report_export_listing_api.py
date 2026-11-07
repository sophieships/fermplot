"""Listing a publication's exports by state, so a page finds the exports still open."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.domain import ReportExportRequest
from app.services import report_exports
from tests.report_export_fixtures import register_worker
from tests.report_export_fixtures import (
    exports as exports,
)

pytestmark = pytest.mark.integration


def _fail(exports, export_id: str) -> None:
    with Session(exports.engine) as db:
        db.execute(
            ReportExportRequest.__table__.update()
            .where(ReportExportRequest.id == UUID(export_id))
            .values(
                state="failed",
                failure_code="render_failed",
                finished_at=func.now(),
                control_revision=2,
            )
        )
        db.commit()


def _listed(exports, publication_id, query: str = "") -> list[tuple[str, str]]:
    response = exports.client.get(f"/api/report-publications/{publication_id}/exports{query}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["next_cursor"] is None
    return [(item["id"], item["state"]) for item in body["items"]]


def test_open_exports_of_one_publication_are_listed_newest_first(exports):
    register_worker(exports.engine)
    first = exports.request().json()["result"]["id"]
    finished = exports.request().json()["result"]["id"]
    latest = exports.request().json()["result"]["id"]
    _fail(exports, finished)
    publication_id = exports.manifest.publication_id
    other = exports.publish(exports.manifest)
    exports.request(other.publication_id)

    assert _listed(exports, publication_id) == [
        (latest, "queued"),
        (finished, "failed"),
        (first, "queued"),
    ]
    assert _listed(exports, publication_id, "?state=queued&state=running") == [
        (latest, "queued"),
        (first, "queued"),
    ]
    assert _listed(exports, publication_id, "?state=succeeded") == []


def test_exports_page_behind_a_cursor_scoped_to_the_publication(exports):
    register_worker(exports.engine)
    older = exports.request().json()["result"]["id"]
    newer = exports.request().json()["result"]["id"]
    path = f"/api/report-publications/{exports.manifest.publication_id}/exports"

    first = exports.client.get(f"{path}?limit=1").json()
    assert [item["id"] for item in first["items"]] == [newer]
    second = exports.client.get(f"{path}?limit=1&cursor={first['next_cursor']}").json()
    assert [item["id"] for item in second["items"]] == [older]
    assert second["next_cursor"] is None

    other = exports.publish(exports.manifest)
    foreign = exports.client.get(
        f"/api/report-publications/{other.publication_id}/exports?cursor={first['next_cursor']}"
    )
    assert foreign.status_code == 422
    assert foreign.json()["detail"]["code"] == "invalid_cursor"


def test_a_viewer_lists_exports_and_an_unseen_publication_is_a_generic_not_found(
    exports, monkeypatch
):
    register_worker(exports.engine)
    export_id = exports.request().json()["result"]["id"]
    exports.act_as(exports.viewer)
    assert _listed(exports, exports.manifest.publication_id) == [(export_id, "queued")]

    unknown = exports.client.get(f"/api/report-publications/{uuid4()}/exports")
    assert unknown.status_code == 404
    monkeypatch.setattr(report_exports, "load_publication_manifest", lambda *args: None)
    hidden = exports.client.get(f"/api/report-publications/{exports.manifest.publication_id}/exports")
    assert hidden.status_code == 404
    assert hidden.json() == unknown.json()
