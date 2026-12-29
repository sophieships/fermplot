"""A cached run-data read is addressed by every identity that can change its bytes."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.endpoints import runs as runs_endpoint
from app.db.database import scientific_read_session
from app.models.domain import MeasurementType, Run
from tests.scientific_read_fixtures import revision_zero_viewer, seed_revision_zero_run


@pytest.mark.integration
@pytest.mark.core
def test_immutable_dataset_ignores_descriptive_changes_and_addresses_catalog(
    guarded_database, monkeypatch
):
    monkeypatch.setenv("IMAGE_TAG", "sha-catalog")
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, run_id, metric_id = seed_revision_zero_run(engine)
        actor = revision_zero_viewer(workspace_id)

        def read(catalog=None):
            with scientific_read_session(engine) as db:
                wire = Response()
                result = runs_endpoint.get_run_data(
                    series_representation="acquisition-v2",
                    request=MagicMock(spec=Request),
                    run_id=str(run_id),
                    response=wire,
                    max_points=1000,
                    quality=None,
                    rev="0",
                    catalog=catalog,
                    release="sha-catalog",
                    actor=actor,
                    db=db,
                )
                return result, wire

        first, unpinned = read()
        assert unpinned.headers["cache-control"] == "private, no-store"
        before, pinned = read(first.catalog_fingerprint)
        assert pinned.headers["cache-control"] == "private, max-age=31536000, immutable"
        assert {"authorization", "cookie", "x-workspace-id"} <= {
            name.strip().lower() for name in pinned.headers["vary"].split(",")
        }
        for field, value in [
            ("name", "Renamed"),
            ("description", "Updated"),
            ("status", "archived"),
            ("run_metadata", {"incomplete": True, "archive_reason": "notes"}),
        ]:
            with Session(engine) as writer:
                setattr(writer.get(Run, run_id), field, value)
                writer.commit()
            after, _ = read(first.catalog_fingerprint)
            assert after.model_dump_json() == before.model_dump_json()
        with Session(engine) as writer:
            writer.get_one(MeasurementType, metric_id).name = "New catalog label"
            writer.commit()
        with pytest.raises(HTTPException) as mismatch:
            read(first.catalog_fingerprint)
        assert mismatch.value.status_code == 409
        assert mismatch.value.detail["current_data_revision"] == "0"
        assert mismatch.value.detail["current_catalog_fingerprint"] != first.catalog_fingerprint
    finally:
        engine.dispose()


@pytest.mark.integration
def test_immutable_dataset_addresses_the_server_release(guarded_database, monkeypatch):
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, run_id, _ = seed_revision_zero_run(engine)
        actor = revision_zero_viewer(workspace_id)

        def detail(if_none_match=None):
            with Session(engine) as db:
                wire = Response()
                result = runs_endpoint.get_run(
                    request=MagicMock(spec=Request),
                    run_id=str(run_id),
                    response=wire,
                    if_none_match=if_none_match,
                    actor=actor,
                    db=db,
                )
                headers = result.headers if isinstance(result, Response) else wire.headers
                return result, headers["etag"]

        def read(catalog, release):
            with scientific_read_session(engine) as db:
                wire = Response()
                runs_endpoint.get_run_data(
                    series_representation="acquisition-v2",
                    request=MagicMock(spec=Request),
                    run_id=str(run_id),
                    response=wire,
                    max_points=1000,
                    quality=None,
                    rev="0",
                    catalog=catalog,
                    release=release,
                    actor=actor,
                    db=db,
                )
                return wire.headers["cache-control"]

        monkeypatch.delenv("IMAGE_TAG", raising=False)
        untagged, untagged_etag = detail()
        assert untagged.server_release is None
        assert read(untagged.catalog_fingerprint, None) == "private, no-store"

        monkeypatch.setenv("IMAGE_TAG", "sha-first")
        first, first_etag = detail()
        assert first.server_release == "sha-first"
        assert first_etag != untagged_etag
        assert (
            read(first.catalog_fingerprint, "sha-first") == "private, max-age=31536000, immutable"
        )
        unchanged, unchanged_etag = detail(first_etag)
        assert unchanged.status_code == 304
        assert unchanged_etag == first_etag
        assert (
            read(first.catalog_fingerprint, "sha-first") == "private, max-age=31536000, immutable"
        )

        monkeypatch.setenv("IMAGE_TAG", "sha-second")
        with pytest.raises(HTTPException) as mismatch:
            read(first.catalog_fingerprint, "sha-first")
        assert mismatch.value.status_code == 409
        assert mismatch.value.detail == {
            "code": "run_data_revision_mismatch",
            "current_data_revision": "0",
            "current_catalog_fingerprint": first.catalog_fingerprint,
        }
        assert mismatch.value.headers["Cache-Control"] == "private, no-store"
        second, second_etag = detail(first_etag)
        assert second.server_release == "sha-second"
        assert second_etag != first_etag
        assert (
            read(second.catalog_fingerprint, "sha-second") == "private, max-age=31536000, immutable"
        )
    finally:
        engine.dispose()
