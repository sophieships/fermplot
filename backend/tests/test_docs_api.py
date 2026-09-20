"""Tests for documentation build endpoint hardening."""

import subprocess
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import Column, Integer, MetaData, Table, create_engine
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.api.endpoints import docs
from app.schemas.auth import Principal


def make_principal(display_name: str = "test-actor") -> Principal:
    """Build a principal for endpoint unit tests."""
    return Principal(
        id=uuid4(),
        display_name=display_name,
        principal_type="service",
        roles=["admin"],
    )


def make_request(method: str = "POST", path: str = "/api/docs/build") -> Request:
    """Build a minimal Starlette request for rate-limited endpoint tests."""
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)


def set_docs_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point the docs build paths at a temporary test directory."""
    backend_dir = tmp_path / "backend"
    source_dir = backend_dir / "docs" / "sphinx"
    build_dir = source_dir / "_build" / "html"
    doctree_dir = source_dir / "_build" / "doctrees"

    source_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(docs, "BACKEND_DIR", backend_dir)
    monkeypatch.setattr(docs, "SPHINX_SOURCE_DIR", source_dir)
    monkeypatch.setattr(docs, "SPHINX_BUILD_DIR", build_dir)
    monkeypatch.setattr(docs, "SPHINX_DOCTREE_DIR", doctree_dir)


class TestBuildDocumentation:
    """Unit tests for the docs build endpoint."""

    def test_build_documentation_success_uses_sphinx_build(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        set_docs_paths(monkeypatch, tmp_path)
        request = make_request()

        with patch.object(
            docs.subprocess,
            "run",
            return_value=subprocess.CompletedProcess(
                args=["sphinx-build"],
                returncode=0,
                stdout="Build finished successfully\n",
                stderr="",
            ),
        ) as mock_run:
            response = docs.build_documentation(
                request=request,
                actor=make_principal("test"),
            )

        assert response == {
            "status": "success",
            "message": "Documentation built successfully",
            "output": "Build finished successfully",
        }

        mock_run.assert_called_once()
        args, kwargs = mock_run.call_args
        assert args[0][0] == "sphinx-build"
        assert kwargs["cwd"] == docs.SPHINX_SOURCE_DIR
        assert kwargs["timeout"] == 60

    def test_build_documentation_sanitizes_and_truncates_output(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        set_docs_paths(monkeypatch, tmp_path)
        monkeypatch.setattr(docs, "DOCS_BUILD_OUTPUT_LIMIT", 80)
        request = make_request()

        leaked_path = docs.SPHINX_SOURCE_DIR / "conf.py"
        leaked_secret = "API_KEY=super-secret-token"
        noisy_output = f"Build failed at {leaked_path}\n{leaked_secret}\nX" * 200

        with patch.object(
            docs.subprocess,
            "run",
            return_value=subprocess.CompletedProcess(
                args=["sphinx-build"],
                returncode=1,
                stdout="",
                stderr=noisy_output,
            ),
        ):
            response = docs.build_documentation(
                request=request,
                actor=make_principal("test"),
            )

        assert response["status"] == "error"
        assert response["message"] == "Documentation build failed"
        assert "super-secret-token" not in response["error"]
        assert str(leaked_path) not in response["error"]
        assert "API_KEY=[redacted]" in response["error"]
        assert "[path]" in response["error"]
        assert response["error"].endswith("...[truncated]")

    def test_build_documentation_timeout_returns_408(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        set_docs_paths(monkeypatch, tmp_path)
        request = make_request()

        with patch.object(
            docs.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(cmd="sphinx-build", timeout=60),
        ):
            with pytest.raises(HTTPException) as exc_info:
                docs.build_documentation(
                    request=request,
                    actor=make_principal("test"),
                )

        assert exc_info.value.status_code == 408
        assert exc_info.value.detail == "Documentation build timed out"


def test_get_table_summary_quotes_table_identifiers(monkeypatch):
    table_name = "metrics; DROP TABLE runs--"
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata = MetaData()
    Table(table_name, metadata, Column("id", Integer, primary_key=True))
    metadata.create_all(engine)

    monkeypatch.setattr(docs, "engine", engine)

    try:
        result = docs.get_table_summary(
            request=make_request(method="GET", path="/api/docs/schema/tables"),
            actor=make_principal("test"),
        )
    finally:
        engine.dispose()

    table_summaries = {table["name"]: table for table in result["tables"]}
    assert table_name in table_summaries
    assert table_summaries[table_name]["row_count"] == 0
    assert table_summaries[table_name]["column_count"] == 1
