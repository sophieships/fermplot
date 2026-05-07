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
from app.core.auth import require_auth
from app.main import app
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

    @pytest.mark.asyncio
    async def test_build_documentation_success_uses_sphinx_build(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """Should invoke sphinx-build directly and return sanitized stdout."""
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
            response = await docs.build_documentation(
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
        assert "make" not in args[0]
        assert kwargs["cwd"] == docs.SPHINX_SOURCE_DIR
        assert kwargs["timeout"] == docs.DOCS_BUILD_TIMEOUT_SECONDS

    @pytest.mark.asyncio
    async def test_build_documentation_sanitizes_and_truncates_output(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """Should redact paths and env values and cap output size."""
        set_docs_paths(monkeypatch, tmp_path)
        monkeypatch.setattr(docs, "DOCS_BUILD_OUTPUT_LIMIT", 80)
        request = make_request()

        leaked_path = docs.SPHINX_SOURCE_DIR / "conf.py"
        leaked_secret = "API_KEY=super-secret-token"
        noisy_output = (
            f"Build failed at {leaked_path}\n"
            f"{leaked_secret}\n"
            "X" * 200
        )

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
            response = await docs.build_documentation(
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

    @pytest.mark.asyncio
    async def test_build_documentation_timeout_returns_408(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """Should surface subprocess timeouts as HTTP 408."""
        set_docs_paths(monkeypatch, tmp_path)
        request = make_request()

        with patch.object(
            docs.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(cmd="sphinx-build", timeout=60),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await docs.build_documentation(
                    request=request,
                    actor=make_principal("test"),
                )

        assert exc_info.value.status_code == 408
        assert exc_info.value.detail == "Documentation build timed out"


@pytest.fixture
def authenticated_client(client):
    """Override auth so endpoint tests exercise docs behavior after auth passes."""
    app.dependency_overrides[require_auth] = lambda: make_principal()
    try:
        yield client
    finally:
        app.dependency_overrides.pop(require_auth, None)


@pytest.mark.asyncio
async def test_get_table_summary_quotes_table_identifiers(monkeypatch):
    """Should safely query row counts for table names requiring quoting."""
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
        result = await docs.get_table_summary(
            request=make_request(method="GET", path="/api/docs/schema/tables"),
            actor=make_principal("test"),
        )
    finally:
        engine.dispose()

    table_summaries = {table["name"]: table for table in result["tables"]}
    assert table_name in table_summaries
    assert table_summaries[table_name]["row_count"] == 0
    assert table_summaries[table_name]["column_count"] == 1


def test_database_docs_assets_serves_file_within_build_dir(
    authenticated_client,
    monkeypatch,
    tmp_path,
):
    """Should serve files that stay within the generated docs directory."""
    build_dir = tmp_path / "html"
    asset_path = build_dir / "_static" / "app.css"
    asset_path.parent.mkdir(parents=True)
    asset_path.write_text("body { color: black; }", encoding="utf-8")
    monkeypatch.setattr(docs, "SPHINX_BUILD_DIR", build_dir)

    response = authenticated_client.get("/api/docs/database/_static/app.css")

    assert response.status_code == 200
    assert response.content == b"body { color: black; }"


def test_database_docs_assets_blocks_path_traversal(
    authenticated_client,
    monkeypatch,
    tmp_path,
):
    """Should reject traversal attempts that resolve outside the docs build dir."""
    build_dir = tmp_path / "html"
    build_dir.mkdir()
    (tmp_path / "outside.txt").write_text("should not be served", encoding="utf-8")
    monkeypatch.setattr(docs, "SPHINX_BUILD_DIR", build_dir)

    response = authenticated_client.get("/api/docs/database/%2e%2e/outside.txt")

    assert response.status_code == 403
    assert response.json()["detail"] == "Access denied"


def test_database_docs_assets_blocks_symlink_escape(
    authenticated_client,
    monkeypatch,
    tmp_path,
):
    """Should reject symlink escapes that point outside the docs build dir."""
    build_dir = tmp_path / "html"
    build_static_dir = build_dir / "_static"
    build_static_dir.mkdir(parents=True)

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / "secret.js").write_text("console.log('secret')", encoding="utf-8")

    symlink_dir = build_static_dir / "linked-outside"
    symlink_dir.symlink_to(outside_dir, target_is_directory=True)
    monkeypatch.setattr(docs, "SPHINX_BUILD_DIR", build_dir)

    response = authenticated_client.get(
        "/api/docs/database/_static/linked-outside/secret.js"
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Access denied"
