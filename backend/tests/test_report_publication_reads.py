"""Report publication reads preserve private scope and stable pagination."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.kernel.refusals import Refusal
from app.models.domain import ReportPublication, Run
from app.schemas.report_publication import parse_manifest
from app.services.report_publication import read_publication
from tests.artifact_fixtures import _timeseries_spec
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import series_study as series_study
from tests.report_publication_fixtures import (
    _artifact,
    _document,
    _pin,
    _place,
    _published,
)
from tests.report_publication_fixtures import (
    study as study,
)

pytestmark = pytest.mark.integration


def test_reads_are_private_paged_scoped_and_generic(study):
    items = _document(study)
    _place(study, items)
    published = [_published(study, items).json()["result"]["id"] for _ in range(3)]
    listed = study.client.get("/api/report-publications", params={"limit": 2})
    assert listed.status_code == 200, listed.text
    assert listed.headers["Cache-Control"] == "private, no-store"
    page = listed.json()
    assert [entry["id"] for entry in page["items"]] == published[::-1][:2]
    assert [entry["edition_number"] for entry in page["items"]] == [3, 2]
    rest = study.client.get(
        "/api/report-publications", params={"limit": 2, "cursor": page["next_cursor"]}
    )
    assert [entry["id"] for entry in rest.json()["items"]] == [published[0]]
    foreign = study.client.get(
        "/api/report-publications",
        params={"limit": 2, "cursor": page["next_cursor"], "board_id": str(uuid4())},
    )
    assert foreign.status_code == 422
    assert foreign.json()["detail"]["code"] == "invalid_cursor"

    unknown = uuid4()
    hidden = study.client.get(f"/api/report-publications/{unknown}")
    assert hidden.status_code == 404
    assert hidden.json()["detail"] == {"code": "not_found"}
    assert str(unknown) not in hidden.text
    assert hidden.headers["Cache-Control"] == "private, no-store"
    detail = study.client.get(f"/api/report-publications/{published[0]}")
    assert detail.headers["ETag"] == f'"report_publication:{published[0]}:1"'


def test_read_verifies_the_frozen_manifest_before_returning_it(study):
    artifact, head = _artifact(study, _timeseries_spec(study))
    items = [_pin("chart", artifact, head, caption="Titer over time")]
    _place(study, items)
    publication_id = UUID(_published(study, items).json()["result"]["id"])

    with Session(study.engine) as db:
        row = db.get_one(ReportPublication, publication_id)
        detail = read_publication(db, study.actor, publication_id)
        assert parse_manifest(detail.manifest).items[0].caption == "Titer over time"

        row.manifest["items"][0]["caption"] = "Altered caption"
        with pytest.raises(Refusal) as error:
            read_publication(db, study.actor, publication_id)

    assert error.value.status == 500
    assert error.value.detail == {"code": "publication_manifest_hash_mismatch"}


def test_publication_search_matches_frozen_titles_and_scopes_the_cursor(study):
    artifact, head = _artifact(study, _timeseries_spec(study))
    items = [_pin("chart", artifact, head)]
    for title in ("FP-510 Methanol review", "FP-510 Methanol results", "FP-510 glucose review"):
        _place(study, items, title=title)
        _published(study, items, title=title)

    params = {"search": "mEtHaNoL", "limit": 1}
    first = study.client.get("/api/report-publications", params=params)
    assert first.status_code == 200, first.text
    assert [item["title"] for item in first.json()["items"]] == ["FP-510 Methanol results"]
    cursor = first.json()["next_cursor"]
    assert cursor
    second = study.client.get("/api/report-publications", params={**params, "cursor": cursor})
    assert second.status_code == 200, second.text
    assert [item["title"] for item in second.json()["items"]] == ["FP-510 Methanol review"]
    assert second.json()["next_cursor"] is None
    wrong_search = study.client.get(
        "/api/report-publications", params={**params, "search": "glucose", "cursor": cursor}
    )
    assert wrong_search.status_code == 422
    assert wrong_search.json()["detail"]["code"] == "invalid_cursor"


def test_archived_source_leaves_the_stored_edition_and_its_etag_unchanged(study):
    items = _document(study)
    _place(study, items)
    publication_id = UUID(_published(study, items).json()["result"]["id"])
    detail = study.client.get(f"/api/report-publications/{publication_id}")
    with Session(study.engine) as db:
        db.get_one(Run, study.run_ids[0]).status = "archived"
        db.commit()
    archived = study.client.get(f"/api/report-publications/{publication_id}")
    assert archived.headers["ETag"] == detail.headers["ETag"]
    assert archived.json()["publication"]["source_status"]["source_state"] == "unavailable"
    assert archived.json()["manifest"] == detail.json()["manifest"]


def test_publication_cursor_keeps_equal_timestamps(study, monkeypatch):
    from sqlalchemy import literal

    from app.services import report_publication as service

    moment = datetime(2026, 9, 7, tzinfo=timezone.utc)
    monkeypatch.setattr(service.func, "now", lambda: literal(moment))
    artifact, head = _artifact(study, _timeseries_spec(study))
    items = [_pin("chart", artifact, head)]
    _place(study, items)
    ids = {_published(study, items).json()["result"]["id"] for _ in range(2)}
    first = study.client.get("/api/report-publications", params={"limit": 1}).json()
    second = study.client.get(
        "/api/report-publications",
        params={
            "limit": 1,
            "cursor": first["next_cursor"],
        },
    ).json()
    assert {entry["id"] for page in (first, second) for entry in page["items"]} == ids
    assert second["next_cursor"] is None
