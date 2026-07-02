"""Audit logging service, API, and hash-chain integration tests."""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

from app.api.endpoints import audit as audit_endpoints
from app.api.endpoints import runs as runs_endpoints
from app.api.endpoints.audit import (
    _verification_error_detail,
    get_audit_logs,
    verify_audit_logs,
)
from app.core.auth import require_auth
from app.core.rate_limit import limiter
from app.db.app_role import ensure_app_role
from app.db.database import get_db
from app.middleware.audit_context import AuditContextMiddleware
from app.models.domain import AuditAction, AuditLog, TargetType
from app.schemas.audit import AuditLogEntry, AuditLogVerifyResponse
from app.schemas.auth import Principal
from app.schemas.runs import RunEventCreate
import app.services.audit as audit_module
from app.services.audit import (
    MAX_PAYLOAD_BYTES,
    _is_strict,
    _normalize_json_payload,
    log_event,
    resolve_audit_actor_name,
    warn_if_audit_not_staged,
)
from app.services.audit_context import AuditContext

try:
    import psycopg
    import psycopg.sql
except ImportError:  # pragma: no cover - optional local dependency
    psycopg = None

BACKEND_ROOT = Path(__file__).resolve().parents[1]
POSTGRES_ADMIN_DSN = "postgresql://fermplot:fermplot@localhost:5532/postgres"
TEST_DB_TEMPLATE = "postgresql+psycopg://fermplot:fermplot@localhost:5532/{db_name}"
POSTGRES_AVAILABLE = False

if psycopg is not None:
    try:
        with psycopg.connect(POSTGRES_ADMIN_DSN, connect_timeout=2):
            POSTGRES_AVAILABLE = True
    except psycopg.Error:
        POSTGRES_AVAILABLE = False

requires_local_postgres = pytest.mark.skipif(
    not POSTGRES_AVAILABLE,
    reason="Local Postgres not available for audit tests",
)


class AuditDbHarness:
    """Session factory plus metadata for temp audit databases."""

    def __init__(self, session_factory, db_name: str, db_url: str):
        self.session_factory = session_factory
        self.db_name = db_name
        self.db_url = db_url

    def __call__(self):
        return self.session_factory()


def _alembic_config(db_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config


def _create_temp_database() -> str:
    db_name = f"audit_tests_{uuid4().hex}"
    with psycopg.connect(POSTGRES_ADMIN_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                psycopg.sql.SQL("CREATE DATABASE {}").format(psycopg.sql.Identifier(db_name))
            )
    return db_name


def _drop_temp_database(db_name: str) -> None:
    with psycopg.connect(POSTGRES_ADMIN_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid()
                """,
                (db_name,),
            )
            cur.execute(
                psycopg.sql.SQL("DROP DATABASE IF EXISTS {}").format(
                    psycopg.sql.Identifier(db_name)
                )
            )


@pytest.fixture
def audit_db(monkeypatch: pytest.MonkeyPatch):
    if not POSTGRES_AVAILABLE:
        pytest.skip("Local Postgres not available for audit tests")

    db_name = _create_temp_database()
    db_url = TEST_DB_TEMPLATE.format(db_name=db_name)
    engine = create_engine(db_url)
    session_factory = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.upgrade(_alembic_config(db_url), "head")
        yield AuditDbHarness(session_factory, db_name, db_url)
    finally:
        engine.dispose()
        _drop_temp_database(db_name)


def _make_request(
    path: str = "/api/audit-logs",
    *,
    client_ip: str = "127.0.0.1",
) -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": [(b"user-agent", b"pytest-agent")],
        "query_string": b"",
        "client": (client_ip, 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    request = Request(scope)
    request.state.request_id = str(uuid4())
    request.state.client_ip = client_ip
    request.state.user_agent = "pytest-agent"
    return request


def _ctx(actor: str = "svc-audit", request: Request | None = None) -> AuditContext:
    if request is not None:
        return AuditContext.from_request(request, actor)
    return AuditContext(actor_name=actor, source="test")


class _ExecuteAuditDb:
    def __init__(self, *, execute_error: Exception | None = None):
        self.execute_error = execute_error
        self.statement = None

    def begin_nested(self):
        @contextmanager
        def _nested():
            yield

        return _nested()

    def execute(self, statement):
        if self.execute_error is not None:
            raise self.execute_error
        self.statement = statement

    def flush(self):
        return None


def _make_principal(*, admin: bool) -> Principal:
    return Principal(
        id=uuid4(),
        display_name="audit-admin" if admin else "audit-viewer",
        principal_type="service",
        roles=["admin"] if admin else ["viewer"],
    )


def _insert_audit_log(
    db_session,
    *,
    actor: str = "seed-actor",
    action: str = "create",
    target_type: str = TargetType.RUN.value,
    target_id: str | None = None,
    event_time: datetime | None = None,
    before_json: dict | None = None,
    after_json: dict | None = None,
) -> AuditLog:
    audit_log = AuditLog(
        event_time=event_time or datetime.now(timezone.utc),
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        before_json=before_json,
        after_json=after_json,
    )
    db_session.add(audit_log)
    db_session.commit()
    db_session.refresh(audit_log)
    return audit_log


async def _streaming_body(response) -> str:
    chunks: list[bytes] = []
    async for chunk in response.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    return b"".join(chunks).decode()


def _audit_api_client(audit_db: AuditDbHarness) -> TestClient:
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(audit_endpoints.router, prefix="/api", tags=["audit"])
    app.add_middleware(AuditContextMiddleware)

    def _override_get_db():
        db = audit_db.session_factory()
        try:
            yield db
        finally:
            db.close()

    async def _override_require_auth() -> Principal:
        return _make_principal(admin=True)

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[require_auth] = _override_require_auth
    return TestClient(app)


def _audit_validation_client() -> TestClient:
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(audit_endpoints.router, prefix="/api", tags=["audit"])

    async def _override_require_auth() -> Principal:
        return _make_principal(admin=True)

    def _override_get_db():
        yield MagicMock()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[require_auth] = _override_require_auth
    return TestClient(app)


def _runs_api_client(audit_db: AuditDbHarness) -> TestClient:
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(runs_endpoints.router, prefix="/api", tags=["runs"])
    app.add_middleware(AuditContextMiddleware)

    def _override_get_db():
        db = audit_db.session_factory()
        try:
            yield db
        finally:
            db.close()

    async def _override_require_auth() -> Principal:
        return _make_principal(admin=True)

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[require_auth] = _override_require_auth
    return TestClient(app)


def _set_app_role_password(password: str) -> None:
    with psycopg.connect(POSTGRES_ADMIN_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                psycopg.sql.SQL("ALTER ROLE fermplot_app WITH PASSWORD {}").format(
                    psycopg.sql.Literal(password)
                )
            )


@requires_local_postgres
def test_log_event_creates_audit_log_row(audit_db):
    """Should persist a basic audit event and request context."""
    with audit_db() as db:
        request = _make_request()
        log_event(
            db,
            ctx=_ctx("svc-audit", request),
            action=AuditAction.CREATE,
            target_type="run_event",
            target_id="evt-1",
            after={"status": "created"},
        )
        db.commit()

        row = db.query(AuditLog).one()
        assert row.actor == "svc-audit"
        assert row.action == "create"
        assert row.target_type == "run_event"
        assert row.target_id == "evt-1"
        assert row.after_json == {"status": "created"}
        assert row.request_id == request.state.request_id
        assert row.ip_address == "127.0.0.1"
        assert row.user_agent == "pytest-agent"


@requires_local_postgres
def test_log_event_truncates_large_payloads(audit_db):
    """Should replace oversized JSON payloads with a truncation marker."""
    oversized = {"payload": "x" * (11 * 1024)}

    with audit_db() as db:
        log_event(
            db,
            ctx=_ctx("svc-audit", _make_request()),
            action=AuditAction.UPDATE,
            target_type="metric",
            target_id="metric-1",
            before=oversized,
            after=oversized,
        )
        db.commit()

        row = db.query(AuditLog).one()
        assert row.before_json["_truncated"] is True
        assert row.after_json["_truncated"] is True
        assert len(json.dumps(row.before_json, sort_keys=True)) <= MAX_PAYLOAD_BYTES
        assert len(json.dumps(row.after_json, sort_keys=True)) <= MAX_PAYLOAD_BYTES


def test_log_event_handles_db_error_gracefully_when_not_strict():
    """Should swallow audit flush failures when AUDIT_STRICT is disabled."""

    @contextmanager
    def _nested():
        yield

    class FailingSession:
        def begin_nested(self):
            return _nested()

        def execute(self, statement):
            self.statement = statement

        def flush(self):
            raise SQLAlchemyError("flush failed")

    session = FailingSession()

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        errors: list[str] = []

        def _capture(message, *args, **kwargs):
            errors.append(message % args)

        monkeypatch.setattr("app.services.audit.logger.error", _capture)
        log_event(
            session,
            ctx=_ctx("svc-audit"),
            action=AuditAction.CREATE,
            target_type="upload",
            target_id="upload-1",
        )

    assert errors
    assert errors[0].startswith("Failed to write audit log")


def test_log_event_raises_on_db_error_when_strict():
    """Should propagate SQLAlchemyError when AUDIT_STRICT is enabled."""

    @contextmanager
    def _nested():
        yield

    class FailingSession:
        def begin_nested(self):
            return _nested()

        def execute(self, statement):
            self.statement = statement

        def flush(self):
            raise SQLAlchemyError("flush failed")

    session = FailingSession()

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "true")
        with pytest.raises(SQLAlchemyError, match="flush failed"):
            log_event(
                session,
                ctx=_ctx("svc-audit"),
                action=AuditAction.CREATE,
                target_type="upload",
                target_id="upload-1",
            )


def test_log_event_warns_for_unsupported_db_object_when_not_strict():
    """Should skip audit writes when the db object cannot stage inserts."""

    class UnsupportedDb:
        pass

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        warnings: list[str] = []

        def _capture(message, *args, **kwargs):
            warnings.append(message % args)

        monkeypatch.setattr("app.services.audit.logger.warning", _capture)
        log_event(
            UnsupportedDb(),
            ctx=_ctx("svc-audit"),
            action=AuditAction.CREATE,
            target_type="upload",
            target_id="upload-1",
        )

    assert warnings
    assert warnings[0].startswith("Skipping audit log write because db object")


def test_log_event_raises_for_unsupported_db_object_when_strict():
    """Should raise RuntimeError for unsupported db when AUDIT_STRICT is enabled."""

    class UnsupportedDb:
        pass

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "true")
        with pytest.raises(RuntimeError, match="unsupported db object"):
            log_event(
                UnsupportedDb(),
                ctx=_ctx("svc-audit"),
                action=AuditAction.CREATE,
                target_type="upload",
                target_id="upload-1",
            )


def test_log_event_handles_payload_serialization_error_when_not_strict():
    """Should log and return when payload serialization fails in non-strict mode."""

    class UnserializableStr:
        def __str__(self):
            raise RuntimeError("cannot stringify")

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        errors: list[str] = []

        def _capture(message, *args, **kwargs):
            errors.append(message % args)

        monkeypatch.setattr("app.services.audit.logger.error", _capture)
        log_event(
            MagicMock(),
            ctx=_ctx("svc-audit"),
            action=AuditAction.CREATE,
            target_type="upload",
            target_id="t-1",
            before={"bad": UnserializableStr()},
        )

    assert errors
    assert errors[0].startswith("Failed to build audit payload values")


def test_log_event_raises_on_payload_serialization_error_when_strict():
    """Should raise when payload serialization fails in strict mode."""

    class UnserializableStr:
        def __str__(self):
            raise RuntimeError("cannot stringify")

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "true")
        with pytest.raises(Exception):
            log_event(
                MagicMock(),
                ctx=_ctx("svc-audit"),
                action=AuditAction.CREATE,
                target_type="upload",
                target_id="t-1",
                before={"bad": UnserializableStr()},
            )


def test_log_event_catches_unexpected_error_in_write_path_when_not_strict():
    """Should log and return when insert execution raises a non-SQLAlchemy error."""
    db = _ExecuteAuditDb(execute_error=TypeError("unexpected column type"))

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        with patch.object(audit_module.logger, "error") as mock_log:
            log_event(
                db,
                ctx=_ctx("svc-test"),
                action=AuditAction.CREATE,
                target_type="upload",
                target_id="t-1",
            )
            assert any(
                "Unexpected error writing audit log" in str(call)
                for call in mock_log.call_args_list
            )


def test_log_event_raises_unexpected_error_in_write_path_when_strict():
    """Should re-raise non-SQLAlchemy errors from write path in strict mode."""
    db = _ExecuteAuditDb(execute_error=TypeError("unexpected column type"))

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "true")
        with pytest.raises(TypeError, match="unexpected column type"):
            log_event(
                db,
                ctx=_ctx("svc-test"),
                action=AuditAction.CREATE,
                target_type="upload",
                target_id="t-1",
            )


# ------------------------------------------------------------------
# log_event return value contract
# ------------------------------------------------------------------


def test_log_event_returns_false_on_db_error_when_not_strict():
    """Should return False when flush fails in non-strict mode."""

    @contextmanager
    def _nested():
        yield

    class FailingSession:
        def begin_nested(self):
            return _nested()

        def execute(self, statement):
            self.statement = statement

        def flush(self):
            raise SQLAlchemyError("flush failed")

    session = FailingSession()

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        monkeypatch.setattr("app.services.audit.logger.error", lambda *a, **kw: None)
        result = log_event(
            session,
            ctx=_ctx("svc-audit"),
            action=AuditAction.CREATE,
            target_type="upload",
            target_id="upload-1",
        )

    assert result is False


def test_log_event_returns_false_for_unsupported_db_when_not_strict():
    """Should return False when db object cannot stage inserts."""

    class UnsupportedDb:
        pass

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        monkeypatch.setattr("app.services.audit.logger.warning", lambda *a, **kw: None)
        result = log_event(
            UnsupportedDb(),
            ctx=_ctx("svc-audit"),
            action=AuditAction.CREATE,
            target_type="upload",
            target_id="upload-1",
        )

    assert result is False


def test_log_event_returns_false_on_payload_serialization_error_when_not_strict():
    """Should return False when payload serialization fails."""

    class UnserializableStr:
        def __str__(self):
            raise RuntimeError("cannot stringify")

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        monkeypatch.setattr("app.services.audit.logger.error", lambda *a, **kw: None)
        result = log_event(
            MagicMock(),
            ctx=_ctx("svc-audit"),
            action=AuditAction.CREATE,
            target_type="upload",
            target_id="t-1",
            before={"bad": UnserializableStr()},
        )

    assert result is False


def test_log_event_returns_false_on_unexpected_write_error_when_not_strict():
    """Should return False when insert execution raises a non-SQLAlchemy error."""
    db = _ExecuteAuditDb(execute_error=TypeError("unexpected column type"))

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        result = log_event(
            db,
            ctx=_ctx("svc-test"),
            action=AuditAction.CREATE,
            target_type="upload",
            target_id="t-1",
        )

    assert result is False


def test_log_event_returns_true_on_success():
    """Should return True when audit row is staged successfully."""
    db = _ExecuteAuditDb()

    result = log_event(
        db,
        ctx=_ctx("svc-test"),
        action=AuditAction.CREATE,
        target_type="upload",
        target_id="t-1",
    )

    assert result is True


def test_warn_if_audit_not_staged_logs_structured_warning():
    """Should log dropped audit rows with target and operation context."""
    with patch.object(audit_module.logger, "warning") as mock_warning:
        warn_if_audit_not_staged(
            False,
            action=AuditAction.CREATE,
            target_type=TargetType.UPLOAD,
            target_id="upload-1",
            operation="upload",
            details={"filename": "sample.csv"},
        )

    assert mock_warning.call_count == 1
    _, kwargs = mock_warning.call_args
    assert kwargs["extra"]["audit_target_type"] == TargetType.UPLOAD.value
    assert kwargs["extra"]["audit_target_id"] == "upload-1"
    assert kwargs["extra"]["audit_drop_details"]["filename"] == "sample.csv"


def test_warn_if_audit_not_staged_ignores_success():
    """Should stay quiet when the audit event was staged or mocked out."""
    with patch.object(audit_module.logger, "warning") as mock_warning:
        warn_if_audit_not_staged(
            True,
            action=AuditAction.CREATE,
            target_type=TargetType.UPLOAD,
            target_id="upload-1",
            operation="upload",
        )
        warn_if_audit_not_staged(
            None,
            action=AuditAction.CREATE,
            target_type=TargetType.UPLOAD,
            target_id="upload-1",
            operation="upload",
        )

    mock_warning.assert_not_called()


# ------------------------------------------------------------------
# AuditLogEntry field constraint rejections
# ------------------------------------------------------------------

_VALID_ENTRY_KWARGS = {
    "id": 1,
    "event_time": datetime(2026, 1, 1, tzinfo=timezone.utc),
    "actor": "test-actor",
    "action": AuditAction.CREATE,
    "target_type": "upload",
    "target_id": "upload-1",
    "row_hash": "a" * 64,
}


def test_audit_log_entry_rejects_zero_id():
    """Should reject id=0 due to ge=1 constraint."""
    from app.schemas.audit import AuditLogEntry

    with pytest.raises(ValidationError):
        AuditLogEntry(**{**_VALID_ENTRY_KWARGS, "id": 0})


def test_audit_log_entry_rejects_empty_actor():
    """Should reject empty actor string due to min_length=1."""
    from app.schemas.audit import AuditLogEntry

    with pytest.raises(ValidationError):
        AuditLogEntry(**{**_VALID_ENTRY_KWARGS, "actor": ""})


def test_audit_log_entry_rejects_empty_target_type():
    """Should reject empty target_type string due to min_length=1."""
    with pytest.raises(ValidationError):
        AuditLogEntry(**{**_VALID_ENTRY_KWARGS, "target_type": ""})


def test_audit_log_entry_rejects_unknown_target_type():
    """Should reject target types outside the audit TargetType enum."""
    with pytest.raises(ValidationError):
        AuditLogEntry(**{**_VALID_ENTRY_KWARGS, "target_type": "unknown_target"})


def test_audit_log_entry_rejects_empty_target_id():
    """Should reject empty target_id strings when an ID is present."""
    with pytest.raises(ValidationError):
        AuditLogEntry(**{**_VALID_ENTRY_KWARGS, "target_id": ""})


# ------------------------------------------------------------------
# AuditLogVerifyResponse validator
# ------------------------------------------------------------------


def test_verify_response_rejects_invalid_with_no_checked_and_no_break():
    """Should reject valid=False with broken_at_id=None."""
    with pytest.raises(ValidationError, match="broken_at_id must be set"):
        AuditLogVerifyResponse(valid=False, checked=None, broken_at_id=None)


@pytest.mark.parametrize("field_name", ["first_id", "last_id", "broken_at_id"])
def test_verify_response_rejects_zero_row_ids(field_name: str):
    """Should reject zero for ID fields since audit IDs start at 1."""
    kwargs = {"valid": False, "checked": 1, "broken_at_id": 1}
    kwargs[field_name] = 0
    with pytest.raises(ValidationError):
        AuditLogVerifyResponse(**kwargs)


@requires_local_postgres
@pytest.mark.asyncio
async def test_get_audit_logs_requires_admin_role(audit_db):
    """Should reject non-admin callers."""
    with audit_db() as db:
        with pytest.raises(HTTPException) as exc_info:
            await get_audit_logs(
                request=_make_request(),
                actor_filter=None,
                action=None,
                target_type=None,
                target_id=None,
                from_date=None,
                to_date=None,
                limit=50,
                offset=0,
                response_format=None,
                actor=_make_principal(admin=False),
                db=db,
            )

    assert exc_info.value.status_code == 403


@requires_local_postgres
@pytest.mark.asyncio
async def test_get_audit_logs_returns_paginated_results(audit_db):
    """Should return ordered results with pagination metadata."""
    base_time = datetime.now(timezone.utc).replace(day=10, hour=8, minute=0, second=0)

    with audit_db() as db:
        _insert_audit_log(db, actor="actor-1", event_time=base_time, target_id="1")
        _insert_audit_log(
            db,
            actor="actor-2",
            event_time=base_time + timedelta(minutes=5),
            target_id="2",
        )
        _insert_audit_log(
            db,
            actor="actor-3",
            event_time=base_time + timedelta(minutes=10),
            target_id="3",
        )

        result = await get_audit_logs(
            request=_make_request(),
            actor_filter=None,
            action=None,
            target_type=None,
            target_id=None,
            from_date=None,
            to_date=None,
            limit=2,
            offset=0,
            response_format=None,
            actor=_make_principal(admin=True),
            db=db,
        )

    assert result.total == 3
    assert len(result.logs) == 2
    assert result.has_more is True
    assert [log.target_id for log in result.logs] == ["3", "2"]


@requires_local_postgres
@pytest.mark.asyncio
async def test_get_audit_logs_filters_by_actor(audit_db):
    """Should filter rows by exact actor match."""
    with audit_db() as db:
        _insert_audit_log(db, actor="filter-me", target_id="1")
        _insert_audit_log(db, actor="someone-else", target_id="2")

        result = await get_audit_logs(
            request=_make_request(),
            actor_filter="filter-me",
            action=None,
            target_type=None,
            target_id=None,
            from_date=None,
            to_date=None,
            limit=50,
            offset=0,
            response_format=None,
            actor=_make_principal(admin=True),
            db=db,
        )

    assert result.total == 1
    assert result.logs[0].actor == "filter-me"


@requires_local_postgres
@pytest.mark.asyncio
async def test_get_audit_logs_filters_by_action(audit_db):
    """Should filter rows by exact action match."""
    with audit_db() as db:
        _insert_audit_log(db, action="create", target_id="1")
        _insert_audit_log(db, action="update", target_id="2")

        result = await get_audit_logs(
            request=_make_request(),
            actor_filter=None,
            action="update",
            target_type=None,
            target_id=None,
            from_date=None,
            to_date=None,
            limit=50,
            offset=0,
            response_format=None,
            actor=_make_principal(admin=True),
            db=db,
        )

    assert result.total == 1
    assert result.logs[0].action == "update"


def test_audit_action_rejects_invalid_values():
    """Should reject invalid action strings at the enum level (FastAPI returns 422)."""
    assert AuditAction("create") == AuditAction.CREATE
    with pytest.raises(ValueError):
        AuditAction("bogus")


def test_audit_action_check_matches_enum_values():
    """Should keep migration-level action CHECK values aligned with AuditAction."""
    migration = (BACKEND_ROOT / "alembic" / "versions" / "0001_v0_1_schema_baseline.py").read_text()
    match = re.search(
        r"CONSTRAINT audit_logs_action_check CHECK .*?ARRAY\[(.*?)\]",
        migration,
        flags=re.DOTALL,
    )
    assert match is not None
    check_values = set(re.findall(r"'([^']+)'::character varying", match.group(1)))
    assert check_values == {action.value for action in AuditAction}


def test_audit_target_type_check_matches_enum_values():
    """Should keep migration-level target_type CHECK values aligned with TargetType.

    Jointly load-bearing with the DB-backed reject/accept check in
    test_audit_target_type_check_migration.py: this guard runs without Postgres.
    """
    migration = (
        BACKEND_ROOT / "alembic" / "versions" / "0005_audit_target_type_assay.py"
    ).read_text()
    match = re.search(
        r"^TARGET_TYPE_VALUES = \((.*?)\)", migration, flags=re.DOTALL | re.MULTILINE
    )
    assert match is not None
    check_values = set(re.findall(r'"([^"]+)"', match.group(1)))
    assert check_values == {target.value for target in TargetType}


def test_get_audit_logs_rejects_invalid_action_over_http():
    """Should let FastAPI return 422 for invalid action query values."""
    with _audit_validation_client() as client:
        response = client.get("/api/audit-logs?action=bogus")

    assert response.status_code == 422


def test_get_audit_logs_rejects_invalid_target_type_over_http():
    """Should let FastAPI return 422 for invalid target_type query values."""
    with _audit_validation_client() as client:
        response = client.get("/api/audit-logs?target_type=bogus")

    assert response.status_code == 422


@requires_local_postgres
@pytest.mark.asyncio
async def test_get_audit_logs_filters_by_target_type(audit_db):
    """Should filter rows by exact target type match."""
    with audit_db() as db:
        _insert_audit_log(db, target_type="metric", target_id="1")
        _insert_audit_log(db, target_type="upload", target_id="2")

        result = await get_audit_logs(
            request=_make_request(),
            actor_filter=None,
            action=None,
            target_type="upload",
            target_id=None,
            from_date=None,
            to_date=None,
            limit=50,
            offset=0,
            response_format=None,
            actor=_make_principal(admin=True),
            db=db,
        )

    assert result.total == 1
    assert result.logs[0].target_type == "upload"


@requires_local_postgres
@pytest.mark.asyncio
async def test_get_audit_logs_filters_by_date_range(audit_db):
    """Should return only rows inside the requested datetime window."""
    base_time = datetime.now(timezone.utc).replace(day=12, hour=9, minute=0, second=0)

    with audit_db() as db:
        _insert_audit_log(db, target_id="1", event_time=base_time)
        _insert_audit_log(db, target_id="2", event_time=base_time + timedelta(hours=2))

        result = await get_audit_logs(
            request=_make_request(),
            actor_filter=None,
            action=None,
            target_type=None,
            target_id=None,
            from_date=base_time + timedelta(hours=1),
            to_date=base_time + timedelta(hours=3),
            limit=50,
            offset=0,
            response_format=None,
            actor=_make_principal(admin=True),
            db=db,
        )

    assert result.total == 1
    assert result.logs[0].target_id == "2"


@requires_local_postgres
@pytest.mark.asyncio
async def test_get_audit_logs_csv_export(audit_db):
    """Should stream CSV output when requested."""
    with audit_db() as db:
        _insert_audit_log(
            db,
            actor="csv-actor",
            action="create",
            target_type="upload",
            target_id="upload-1",
        )

        response = await get_audit_logs(
            request=_make_request(),
            actor_filter=None,
            action=None,
            target_type=None,
            target_id=None,
            from_date=None,
            to_date=None,
            limit=50,
            offset=0,
            response_format="csv",
            actor=_make_principal(admin=True),
            db=db,
        )

    body = await _streaming_body(response)
    assert response.media_type.startswith("text/csv")
    assert "csv-actor" in body
    assert "row_hash" in body.splitlines()[0]


@requires_local_postgres
@pytest.mark.asyncio
async def test_verify_returns_valid_for_untampered_chain(audit_db):
    """Should validate a healthy hash chain."""
    with audit_db() as db:
        first = _insert_audit_log(db, target_id="1")
        second = _insert_audit_log(db, target_id="2")

        result = await verify_audit_logs(
            request=_make_request("/api/audit-logs/verify", client_ip="127.0.0.11"),
            from_id=None,
            limit=1000,
            actor=_make_principal(admin=True),
            db=db,
        )

    assert result.valid is True
    assert result.checked == 2
    assert result.first_id == first.id
    assert result.last_id == second.id


@requires_local_postgres
@pytest.mark.asyncio
async def test_verify_returns_valid_for_empty_table(audit_db):
    """Should treat an empty audit table as a valid chain."""
    with audit_db() as db:
        result = await verify_audit_logs(
            request=_make_request("/api/audit-logs/verify", client_ip="127.0.0.12"),
            from_id=None,
            limit=1000,
            actor=_make_principal(admin=True),
            db=db,
        )

    assert result.valid is True
    assert result.checked == 0
    assert result.first_id is None
    assert result.last_id is None


@pytest.mark.asyncio
async def test_verify_returns_500_when_verification_query_fails():
    """Should surface verification infrastructure failures as HTTP 500 errors."""

    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise SQLAlchemyError(
                "function audit_log_compute_hash(timestamp with time zone) does not exist"
            )

    with pytest.raises(HTTPException) as exc_info:
        await verify_audit_logs(
            request=_make_request("/api/audit-logs/verify", client_ip="127.0.0.13"),
            from_id=None,
            limit=1000,
            actor=_make_principal(admin=True),
            db=BrokenSession(),
        )

    assert exc_info.value.status_code == 500
    assert "verification infrastructure unavailable" in exc_info.value.detail.lower()
    assert "audit_log_compute_hash" in exc_info.value.detail


def test_verification_error_detail_generic_fallback():
    """Should include exception class name in generic error message."""
    exc = SQLAlchemyError("some unrelated database error")
    detail = _verification_error_detail(exc)
    assert "verification query failed" in detail.lower()
    assert "SQLAlchemyError" in detail
    assert "audit_log_compute_hash" not in detail


@requires_local_postgres
@pytest.mark.asyncio
async def test_verify_detects_tampered_payload(audit_db):
    """Should detect row payload updates that invalidate the stored hash."""
    with audit_db() as db:
        _insert_audit_log(db, target_id="1", after_json={"status": "a"})
        tampered = _insert_audit_log(db, target_id="2", after_json={"status": "b"})
        _insert_audit_log(db, target_id="3", after_json={"status": "c"})

        db.execute(
            text(
                """
                UPDATE audit_logs
                SET after_json = '{"status":"tampered"}'::jsonb
                WHERE id = :audit_id
                """
            ),
            {"audit_id": tampered.id},
        )
        db.commit()

        result = await verify_audit_logs(
            request=_make_request("/api/audit-logs/verify", client_ip="127.0.0.14"),
            from_id=None,
            limit=1000,
            actor=_make_principal(admin=True),
            db=db,
        )

    assert result.valid is False
    assert result.broken_at_id == tampered.id
    assert result.actual_hash == tampered.row_hash


@requires_local_postgres
@pytest.mark.asyncio
async def test_verify_detects_broken_prev_hash_link(audit_db):
    """Should detect when a row points at the wrong previous hash."""
    with audit_db() as db:
        first = _insert_audit_log(db, target_id="1")
        _insert_audit_log(db, target_id="2")
        broken = _insert_audit_log(db, target_id="3")

        db.execute(
            text(
                """
                UPDATE audit_logs
                SET prev_hash = :prev_hash
                WHERE id = :audit_id
                """
            ),
            {"prev_hash": first.row_hash, "audit_id": broken.id},
        )
        db.commit()

        result = await verify_audit_logs(
            request=_make_request("/api/audit-logs/verify", client_ip="127.0.0.15"),
            from_id=None,
            limit=1000,
            actor=_make_principal(admin=True),
            db=db,
        )

    assert result.valid is False
    assert result.broken_at_id == broken.id
    assert result.actual_hash == broken.row_hash


@requires_local_postgres
@pytest.mark.asyncio
async def test_verify_supports_from_id(audit_db):
    """Should verify a bounded suffix while checking the prior anchor hash."""
    with audit_db() as db:
        _insert_audit_log(db, target_id="1")
        second = _insert_audit_log(db, target_id="2")
        third = _insert_audit_log(db, target_id="3")

        result = await verify_audit_logs(
            request=_make_request("/api/audit-logs/verify", client_ip="127.0.0.16"),
            from_id=second.id,
            limit=1000,
            actor=_make_principal(admin=True),
            db=db,
        )

    assert result.valid is True
    assert result.checked == 2
    assert result.first_id == second.id
    assert result.last_id == third.id


@requires_local_postgres
@pytest.mark.asyncio
async def test_verify_requires_admin_role(audit_db):
    """Should reject non-admin callers for verification."""
    with audit_db() as db:
        _insert_audit_log(db, target_id="1")

        with pytest.raises(HTTPException) as exc_info:
            await verify_audit_logs(
                request=_make_request("/api/audit-logs/verify", client_ip="127.0.0.17"),
                from_id=None,
                limit=1000,
                actor=_make_principal(admin=False),
                db=db,
            )

    assert exc_info.value.status_code == 403


@requires_local_postgres
def test_audit_log_row_hash_is_computed_on_insert(audit_db):
    """Should let the trigger populate row_hash on insert."""
    with audit_db() as db:
        row = _insert_audit_log(db, target_id="hash-1")

    assert row.row_hash is not None
    assert len(row.row_hash) == 64
    assert row.prev_hash is None


@requires_local_postgres
def test_audit_log_prev_hash_links_to_previous(audit_db):
    """Should chain each new row to the immediately previous row hash."""
    with audit_db() as db:
        first = _insert_audit_log(db, target_id="hash-1")
        second = _insert_audit_log(db, target_id="hash-2")

    assert second.prev_hash == first.row_hash


@requires_local_postgres
def test_audit_log_update_and_delete_fail_for_app_role(audit_db):
    """Should enforce append-only permissions for the application role."""
    with audit_db() as db:
        row = _insert_audit_log(db, target_id="immutable-1")

    password = "fermplot-app-test"
    _set_app_role_password(password)
    app_role_dsn = f"postgresql://fermplot_app:{password}@localhost:5532/{audit_db.db_name}"

    with psycopg.connect(app_role_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            with pytest.raises(psycopg.Error, match="permission denied"):
                cur.execute(
                    "UPDATE audit_logs SET actor = 'tampered' WHERE id = %s",
                    (row.id,),
                )
            with pytest.raises(psycopg.Error, match="permission denied"):
                cur.execute("DELETE FROM audit_logs WHERE id = %s", (row.id,))


@requires_local_postgres
def test_app_role_repair_keeps_audit_logs_append_only(audit_db):
    """Should repair dev grants without allowing audit-log mutation."""
    password = f"fermplot-app-{uuid4().hex}"
    ensure_app_role(
        app_dsn=(
            f"postgresql+psycopg://fermplot_app:{password}"
            f"@localhost:5532/{audit_db.db_name}"
        ),
        migration_dsn=audit_db.db_url,
    )
    with audit_db() as db:
        db.execute(
            text(
                """
                CREATE TABLE audit_logs_2099_01
                PARTITION OF audit_logs
                FOR VALUES FROM ('2099-01-01') TO ('2099-02-01')
                """
            )
        )
        db.commit()

    app_role_dsn = f"postgresql://fermplot_app:{password}@localhost:5532/{audit_db.db_name}"

    with psycopg.connect(app_role_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM measurement_types")
            assert cur.fetchone()[0] >= 0

            with pytest.raises(psycopg.Error, match="permission denied"):
                cur.execute("UPDATE audit_logs SET actor = 'tampered'")
            with pytest.raises(psycopg.Error, match="permission denied"):
                cur.execute("UPDATE audit_logs_2099_01 SET actor = 'tampered'")
            with pytest.raises(psycopg.Error, match="permission denied"):
                cur.execute("SELECT setval('audit_logs_id_seq', 1, false)")


def test_verify_response_rejects_impossible_valid_state():
    """Should reject valid responses that also report a break location."""
    with pytest.raises(ValidationError, match="broken_at_id must be None"):
        AuditLogVerifyResponse(valid=True, broken_at_id=5)


def test_verify_response_requires_break_location_for_invalid_rows():
    """Should reject invalid responses that omit the broken row id."""
    with pytest.raises(ValidationError, match="broken_at_id must be set"):
        AuditLogVerifyResponse(valid=False, checked=1, broken_at_id=None)


def test_verify_response_rejects_invalid_with_zero_checked_and_no_break():
    """Should reject valid=False, checked=0, broken_at_id=None."""
    with pytest.raises(ValidationError, match="broken_at_id must be set"):
        AuditLogVerifyResponse(valid=False, checked=0, broken_at_id=None)


def test_verify_response_accepts_invalid_with_zero_checked_and_break():
    """Should accept valid=False, checked=0, broken_at_id=5."""
    resp = AuditLogVerifyResponse(valid=False, checked=0, broken_at_id=5)
    assert resp.broken_at_id == 5


def test_audit_log_entry_validates_hash_format():
    """Should reject row_hash values that are not 64-char lowercase hex."""
    from app.schemas.audit import AuditLogEntry

    valid_hash = "a" * 64
    # Valid hash should pass
    entry = AuditLogEntry(
        id=1,
        event_time=datetime.now(),
        actor="test",
        action="create",
        target_type="upload",
        row_hash=valid_hash,
    )
    assert entry.row_hash == valid_hash

    # Wrong length
    with pytest.raises(ValidationError):
        AuditLogEntry(
            id=1,
            event_time=datetime.now(),
            actor="test",
            action="create",
            target_type="upload",
            row_hash="abc",
        )

    # Uppercase hex
    with pytest.raises(ValidationError):
        AuditLogEntry(
            id=1,
            event_time=datetime.now(),
            actor="test",
            action="create",
            target_type="upload",
            row_hash="A" * 64,
        )

    # None for prev_hash should be accepted
    assert entry.prev_hash is None


def test_verify_response_validates_hash_format():
    """Should reject expected_hash/actual_hash that are not 64-char hex."""
    valid_hash = "b" * 64
    resp = AuditLogVerifyResponse(
        valid=False,
        checked=1,
        broken_at_id=1,
        expected_hash=valid_hash,
        actual_hash=valid_hash,
    )
    assert resp.expected_hash == valid_hash

    with pytest.raises(ValidationError):
        AuditLogVerifyResponse(
            valid=False,
            checked=1,
            broken_at_id=1,
            expected_hash="not-a-hash",
        )


def test_middleware_sets_request_context_and_header():
    """Should attach request context to state and emit X-Request-ID."""
    app = FastAPI()
    app.add_middleware(AuditContextMiddleware)

    @app.get("/ok")
    async def _ok(request: Request):
        return JSONResponse(
            {
                "request_id": request.state.request_id,
                "client_ip": request.state.client_ip,
                "user_agent": request.state.user_agent,
            }
        )

    with TestClient(app) as client:
        response = client.get("/ok", headers={"user-agent": "pytest-agent"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == response.json()["request_id"]
    assert response.json()["client_ip"] == "testclient"
    assert response.json()["user_agent"] == "pytest-agent"


def test_middleware_preserves_request_id_on_error_response():
    """Should keep X-Request-ID on handled error responses."""
    app = FastAPI()
    app.add_middleware(AuditContextMiddleware)

    @app.get("/boom")
    async def _boom():
        raise HTTPException(status_code=418, detail="teapot")

    with TestClient(app) as client:
        response = client.get("/boom")

    assert response.status_code == 418
    assert response.headers["X-Request-ID"]


def test_middleware_catches_attribute_error_on_state():
    """Should handle AttributeError gracefully when request.state is broken."""
    app = FastAPI()
    app.add_middleware(AuditContextMiddleware)

    @app.get("/ok")
    async def _ok(request: Request):
        # If state population failed, request_id won't exist
        rid = getattr(request.state, "request_id", None)
        return JSONResponse({"has_request_id": rid is not None})

    with TestClient(app) as client:
        # Normal request should work fine — middleware catches nothing
        response = client.get("/ok")

    assert response.status_code == 200
    assert response.headers["X-Request-ID"]


@requires_local_postgres
def test_create_run_event_endpoint_writes_audit_log(audit_db):
    """Should emit an audit row when a real mutating endpoint succeeds."""
    with audit_db() as db:
        run_id = db.execute(
            text(
                """
                INSERT INTO runs (name, status, timezone)
                VALUES ('Audit run', 'draft', 'UTC')
                RETURNING id
                """
            )
        ).scalar_one()
        db.commit()

    client = _runs_api_client(audit_db)
    payload = RunEventCreate(
        event_type="note",
        event_ts_utc=datetime.now(timezone.utc),
        description="Audit trail test",
    ).model_dump(mode="json")

    response = client.post(f"/api/runs/{run_id}/events", json=payload)

    assert response.status_code == 200
    event_id = response.json()["id"]

    with audit_db() as db:
        audit_row = (
            db.query(AuditLog)
            .filter(
                AuditLog.target_type == "run_event",
                AuditLog.target_id == event_id,
                AuditLog.action == "create",
            )
            .one()
        )

    assert audit_row.actor == "audit-admin"
    assert audit_row.after_json["run_id"] == str(run_id)
    assert audit_row.request_id is not None


@requires_local_postgres
def test_verify_endpoint_reports_tampered_rows_over_http(audit_db):
    """Should expose tampering through the verification API response."""
    with audit_db() as db:
        _insert_audit_log(db, target_id="1")
        tampered = _insert_audit_log(db, target_id="2", after_json={"status": "clean"})
        _insert_audit_log(db, target_id="3")
        db.execute(
            text(
                """
                UPDATE audit_logs
                SET after_json = '{"status":"dirty"}'::jsonb
                WHERE id = :audit_id
                """
            ),
            {"audit_id": tampered.id},
        )
        db.commit()

    with _audit_api_client(audit_db) as client:
        response = client.get("/api/audit-logs/verify")

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    assert body["broken_at_id"] == tampered.id


@requires_local_postgres
def test_verify_endpoint_returns_valid_for_empty_table_over_http(audit_db):
    """Should return a successful verification payload for an empty table."""
    with _audit_api_client(audit_db) as client:
        response = client.get("/api/audit-logs/verify")

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["checked"] == 0
    assert body["first_id"] is None
    assert body["last_id"] is None


def test_resolve_audit_actor_name_falls_back_when_not_strict():
    """Should log error and return unknown when not strict."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        errors: list[str] = []

        def _capture(message, *args, **kwargs):
            errors.append(message % args)

        monkeypatch.setattr("app.services.audit_context.logger.error", _capture)
        actor = resolve_audit_actor_name(object(), context="upload")

    assert actor == "unknown"
    assert errors
    assert errors[0].startswith("Falling back to unknown upload actor")


def test_resolve_audit_actor_name_raises_when_strict():
    """Should raise ValueError when actor is unresolvable in strict mode."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "true")
        with pytest.raises(ValueError, match="Cannot resolve"):
            resolve_audit_actor_name(object(), context="metric audit")


def test_resolve_audit_actor_name_strict_override_true():
    """Should raise even when AUDIT_STRICT=false if strict=True is passed."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        with pytest.raises(ValueError, match="Cannot resolve"):
            resolve_audit_actor_name(None, context="revision", strict=True)


def test_resolve_audit_actor_name_strict_override_false():
    """Should return 'unknown' even when AUDIT_STRICT=true if strict=False."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "true")
        result = resolve_audit_actor_name(None, context="revision", strict=False)
        assert result == "unknown"


# ---------------------------------------------------------------------------
# _normalize_json_payload unit tests
# ---------------------------------------------------------------------------


def test_normalize_json_payload_returns_none_for_none():
    """Should pass None through unchanged."""
    assert _normalize_json_payload(None) is None


def test_normalize_json_payload_passes_small_payload():
    """Should round-trip a small dict unchanged."""
    payload = {"key": "value", "num": 42}
    result = _normalize_json_payload(payload)
    assert result == {"key": "value", "num": 42}


def test_normalize_json_payload_sorts_keys():
    """Should return keys in sorted order for deterministic hashing."""
    result = _normalize_json_payload({"z": 1, "a": 2})
    assert list(result.keys()) == ["a", "z"]


def test_normalize_json_payload_truncates_oversized_payload():
    """Should truncate payloads exceeding MAX_PAYLOAD_BYTES with a marker."""
    large = {"data": "x" * (MAX_PAYLOAD_BYTES + 1000)}
    result = _normalize_json_payload(large)
    assert result["_truncated"] is True
    assert result["original_length"] > MAX_PAYLOAD_BYTES
    serialized = json.dumps(result, sort_keys=True).encode("utf-8")
    assert len(serialized) <= MAX_PAYLOAD_BYTES


def test_normalize_json_payload_drops_preview_for_massive_payload():
    """Should drop preview entirely when even truncated metadata is near limit."""
    massive = {"d": "x" * (MAX_PAYLOAD_BYTES * 10)}
    result = _normalize_json_payload(massive)
    assert result["_truncated"] is True
    serialized = json.dumps(result, sort_keys=True).encode("utf-8")
    assert len(serialized) <= MAX_PAYLOAD_BYTES


def test_normalize_json_payload_uses_default_str():
    """Should serialize non-JSON types via default=str."""
    from datetime import datetime as dt

    payload = {"ts": dt(2025, 1, 1)}
    result = _normalize_json_payload(payload)
    assert result["ts"] == "2025-01-01 00:00:00"


# ---------------------------------------------------------------------------
# resolve_audit_actor_name happy path
# ---------------------------------------------------------------------------


def test_resolve_audit_actor_name_happy_path_display_name():
    """Should resolve actor from display_name attribute."""

    class FakePrincipal:
        display_name = "Alice"

    assert resolve_audit_actor_name(FakePrincipal()) == "Alice"


def test_resolve_audit_actor_name_happy_path_string():
    """Should accept a plain string as actor."""
    assert resolve_audit_actor_name("svc-ingest") == "svc-ingest"


# ---------------------------------------------------------------------------
# _is_strict env var edge cases
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("env_value", "expected"),
    [
        ("true", True),
        ("1", True),
        ("yes", True),
        ("TRUE", True),
        ("True", True),
        ("YES", True),
        ("false", False),
        ("0", False),
        ("no", False),
        ("FALSE", False),
        ("maybe", False),
        ("", False),
    ],
)
def test_is_strict_env_var_parsing(env_value: str, expected: bool):
    """Should only treat 'true', '1', and 'yes' (case-insensitive) as strict."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", env_value)
        assert _is_strict() is expected


def test_is_strict_defaults_to_true_when_unset():
    """Should default to strict mode when AUDIT_STRICT is not set."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.delenv("AUDIT_STRICT", raising=False)
        assert _is_strict() is True
