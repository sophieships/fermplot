"""Audit logging service, API, and hash-chain integration tests."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

from app.api.endpoints.audit import get_audit_logs, verify_audit_logs
from app.models.domain import AuditLog
from app.schemas.auth import Principal
from app.services.audit import MAX_JSON_CHARS, log_event

try:
    import psycopg
    import psycopg.sql
except Exception:  # pragma: no cover - optional local dependency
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
                psycopg.sql.SQL("CREATE DATABASE {}").format(
                    psycopg.sql.Identifier(db_name)
                )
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
        yield session_factory
    finally:
        engine.dispose()
        _drop_temp_database(db_name)


def _make_request(path: str = "/api/audit-logs") -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": [(b"user-agent", b"pytest-agent")],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    request = Request(scope)
    request.state.request_id = str(uuid4())
    request.state.client_ip = "127.0.0.1"
    request.state.user_agent = "pytest-agent"
    return request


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
    target_type: str = "seed",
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


@requires_local_postgres
def test_log_event_creates_audit_log_row(audit_db):
    """Should persist a basic audit event and request context."""
    with audit_db() as db:
        request = _make_request()
        log_event(
            db,
            actor="svc-audit",
            action="create",
            target_type="run_event",
            target_id="evt-1",
            after={"status": "created"},
            request=request,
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
            actor="svc-audit",
            action="update",
            target_type="metric",
            target_id="metric-1",
            before=oversized,
            after=oversized,
            request=_make_request(),
        )
        db.commit()

        row = db.query(AuditLog).one()
        assert row.before_json["_truncated"] is True
        assert row.after_json["_truncated"] is True
        assert len(json.dumps(row.before_json, sort_keys=True)) <= MAX_JSON_CHARS
        assert len(json.dumps(row.after_json, sort_keys=True)) <= MAX_JSON_CHARS


def test_log_event_handles_db_error_gracefully():
    """Should swallow audit flush failures and log a warning."""

    @contextmanager
    def _nested():
        yield

    class FailingSession:
        def begin_nested(self):
            return _nested()

        def add(self, obj):
            self.obj = obj

        def flush(self):
            raise SQLAlchemyError("flush failed")

    session = FailingSession()

    with pytest.MonkeyPatch.context() as monkeypatch:
        warnings: list[str] = []

        def _capture(message, *args, **kwargs):
            warnings.append(message % args)

        monkeypatch.setattr("app.services.audit.logger.warning", _capture)
        log_event(
            session,
            actor="svc-audit",
            action="create",
            target_type="upload",
            target_id="upload-1",
        )

    assert warnings
    assert warnings[0].startswith("Failed to write audit log")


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
            request=_make_request("/api/audit-logs/verify"),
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
async def test_verify_requires_admin_role(audit_db):
    """Should reject non-admin callers for verification."""
    with audit_db() as db:
        _insert_audit_log(db, target_id="1")

        with pytest.raises(HTTPException) as exc_info:
            await verify_audit_logs(
                request=_make_request("/api/audit-logs/verify"),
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
