"""Regression tests for ingestion endpoint auth wiring."""

import inspect
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.params import Depends as DependsParam
from fastapi.routing import APIRoute

from app.api.endpoints.ingestion import (
    get_ingestion_job,
    list_run_ingestions,
    reprocess_data_source,
    router,
)
from app.core.auth import require_auth
from app.models.domain import DataSource, IngestionJob
from app.schemas.auth import Principal


def _assert_signature_does_not_require_auth(func) -> None:
    for parameter in inspect.signature(func).parameters.values():
        if isinstance(parameter.default, DependsParam):
            assert parameter.default.dependency is not require_auth


def _get_route(path: str, method: str) -> APIRoute:
    for route in router.routes:
        if isinstance(route, APIRoute) and route.path == path and method in route.methods:
            return route
    raise AssertionError(f"Route not found: {method} {path}")


def test_ingestion_router_declares_require_auth_dependency():
    assert any(dep.dependency is require_auth for dep in router.dependencies)


def test_ingestion_handlers_do_not_declare_require_auth_directly():
    _assert_signature_does_not_require_auth(list_run_ingestions)
    _assert_signature_does_not_require_auth(get_ingestion_job)
    _assert_signature_does_not_require_auth(reprocess_data_source)


def test_all_ingestion_routes_include_require_auth_dependency():
    routes = [
        _get_route("/runs/{run_id}/ingestions", "GET"),
        _get_route("/ingestions/{job_id}", "GET"),
        _get_route("/ingestions/{data_source_id}/reprocess", "POST"),
    ]

    for route in routes:
        assert any(dep.call is require_auth for dep in route.dependant.dependencies)


def test_reprocess_missing_source_file_returns_structured_404(monkeypatch):
    data_source_id = str(uuid4())
    data_source = DataSource(
        id=uuid4(),
        run_id=uuid4(),
        source_type="csv_upload",
        source_name="missing.csv",
    )

    class _FakeDB:
        committed = False
        rolled_back = False
        added = []

        def get(self, model, identifier):
            if model is DataSource and identifier == data_source_id:
                return data_source
            if model is IngestionJob:
                for obj in self.added:
                    if isinstance(obj, IngestionJob) and obj.id == identifier:
                        return obj
            return None

        def add(self, obj):
            self.added.append(obj)

        def flush(self):
            for obj in self.added:
                if getattr(obj, "id", None) is None:
                    obj.id = uuid4()

        def commit(self):
            self.committed = True

        def rollback(self):
            self.rolled_back = True

    class _MissingSourcePipeline:
        def __init__(self, db):
            self.db = db

        def reprocess(self, **kwargs):
            raise FileNotFoundError("/uploads/source/missing.csv")

    monkeypatch.setattr(
        "app.api.endpoints.ingestion.IngestionPipeline",
        _MissingSourcePipeline,
    )
    db = _FakeDB()

    handler = inspect.unwrap(reprocess_data_source)
    with pytest.raises(HTTPException) as caught:
        handler(
            request=SimpleNamespace(),
            data_source_id=data_source_id,
            actor=Principal(
                id=uuid4(),
                display_name="test-actor",
                principal_type="service",
                roles=["admin"],
            ),
            db=db,
        )

    assert caught.value.status_code == 404
    assert caught.value.detail == {
        "code": "source_file_missing",
        "data_source_id": data_source_id,
        "message": "Retained source file is missing",
        "file_path": "/uploads/source/missing.csv",
    }
    assert db.committed is True
    assert db.rolled_back is True
