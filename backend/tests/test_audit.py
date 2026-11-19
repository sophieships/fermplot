"""Audit logging service, API and append-only privilege tests."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

from app.api.endpoints import audit as audit_endpoints
from app.api.endpoints.audit import get_audit_logs
from app.core.auth import require_auth
from app.core.rate_limit import limiter
from app.db.app_role import ensure_app_role
from app.db.database import SessionLocal, get_db
from app.middleware.audit_context import AuditContextMiddleware
from app.models.domain import AuditAction, AuditLog, ServicePrincipal, TargetType
from app.models.experiments import Run
from app.schemas.audit import AuditLogEntry
from app.schemas.auth import Principal
from app.schemas.runs import RunEventCreate
import app.services.audit as audit_module
from app.services.audit import (
    MAX_PAYLOAD_BYTES,
    _is_strict,
    _normalize_json_payload,
    log_event,
    resolve_audit_actor_name,
    stage_required_audit,
    warn_if_audit_not_staged,
)
from app.services.audit_context import AuditContext
from tests.unit_resolution_support import register_ingest_principal

import psycopg
import psycopg.sql

requires_guarded_postgres = pytest.mark.integration


class AuditDbHarness:
    """Session factory plus metadata for temp audit databases."""

    def __init__(self, session_factory, db_name: str, db_url: str):
        self.session_factory = session_factory
        self.db_name = db_name
        self.db_url = db_url

    def __call__(self):
        return self.session_factory()


@pytest.fixture
def audit_db(guarded_database, monkeypatch: pytest.MonkeyPatch):
    db_url = guarded_database.migration_database_url
    db_name = make_url(db_url).database
    engine = create_engine(db_url)
    session_factory = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        yield AuditDbHarness(session_factory, db_name, db_url)
    finally:
        engine.dispose()


@pytest.fixture
def audit_request(http_request):
    """Build GET requests carrying the request id the audit middleware assigns."""

    def build(path: str = "/api/audit-logs", *, client_ip: str = "127.0.0.1") -> Request:
        return http_request(
            "GET",
            path,
            headers=[(b"user-agent", b"pytest-agent")],
            client_ip=client_ip,
            request_id=str(uuid4()),
        )

    return build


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
        platform_roles=["admin"] if admin else [],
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


@contextmanager
def _temporary_app_role(audit_db: AuditDbHarness):
    role_name = f"fermplot_test_app_{uuid4().hex[:12]}"
    password = f"pw-{uuid4().hex}"
    app_url = make_url(audit_db.db_url).set(
        drivername="postgresql",
        username=role_name,
        password=password,
    )
    app_role_dsn = app_url.render_as_string(hide_password=False)
    ensure_app_role(app_dsn=app_role_dsn, migration_dsn=audit_db.db_url)
    try:
        yield app_role_dsn
    finally:
        owner_dsn = (
            make_url(audit_db.db_url)
            .set(drivername="postgresql")
            .render_as_string(hide_password=False)
        )
        with psycopg.connect(owner_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    psycopg.sql.SQL("DROP OWNED BY {}").format(psycopg.sql.Identifier(role_name))
                )
                cur.execute(
                    psycopg.sql.SQL("DROP ROLE IF EXISTS {}").format(
                        psycopg.sql.Identifier(role_name)
                    )
                )


@requires_guarded_postgres
def test_log_event_creates_audit_log_row(audit_db, audit_request):
    with audit_db() as db:
        request = audit_request()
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


@requires_guarded_postgres
def test_log_event_truncates_large_payloads(audit_db, audit_request):
    oversized = {"payload": "x" * (11 * 1024)}

    with audit_db() as db:
        log_event(
            db,
            ctx=_ctx("svc-audit", audit_request()),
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


@requires_guarded_postgres
def test_stage_required_audit_returns_the_existing_row_for_a_repeated_key(audit_db):
    key = f"replay-{uuid4()}"

    def stage() -> int:
        with audit_db() as db:
            audit_id = stage_required_audit(
                db,
                ctx=_ctx("svc-replay"),
                action=AuditAction.UPDATE,
                target_type="metric",
                target_id="metric-1",
                after={"attempt": "any"},
                idempotency_key=key,
            )
            db.commit()
            return audit_id

    first = stage()
    second = stage()

    with audit_db() as db:
        rows = db.query(AuditLog).filter(AuditLog.idempotency_key == key).all()
    assert [row.id for row in rows] == [first]
    assert second == first
    assert rows[0].after_json == {"attempt": "any"}


def test_log_event_raises_on_db_error_when_strict():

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


def test_log_event_raises_for_unsupported_db_object_when_strict():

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


def test_log_event_raises_on_payload_serialization_error_when_not_strict():

    class UnserializableStr:
        def __str__(self):
            raise RuntimeError("cannot stringify")

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        with pytest.raises(RuntimeError, match="cannot stringify"):
            log_event(
                MagicMock(),
                ctx=_ctx("svc-audit"),
                action=AuditAction.CREATE,
                target_type="upload",
                target_id="t-1",
                before={"bad": UnserializableStr()},
            )


def test_log_event_raises_unexpected_write_error_when_not_strict():
    db = _ExecuteAuditDb(execute_error=TypeError("unexpected column type"))

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        with pytest.raises(TypeError, match="unexpected column type"):
            log_event(
                db,
                ctx=_ctx("svc-test"),
                action=AuditAction.CREATE,
                target_type="upload",
                target_id="t-1",
            )


def test_log_event_returns_false_on_db_error_when_not_strict():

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


def test_log_event_returns_true_on_success():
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


_VALID_ENTRY_KWARGS = {
    "id": 1,
    "event_time": datetime(2026, 1, 1, tzinfo=timezone.utc),
    "actor": "test-actor",
    "action": AuditAction.CREATE,
    "target_type": "upload",
    "target_id": "upload-1",
}


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        pytest.param("id", 0, id="zero_id"),
        pytest.param("actor", "", id="empty_actor"),
        pytest.param("target_type", "", id="empty_target_type"),
        pytest.param("target_type", "unknown_target", id="unknown_target_type"),
        pytest.param("target_id", "", id="empty_target_id"),
    ],
)
def test_audit_log_entry_rejects_invalid_field(field_name: str, value: object):
    with pytest.raises(ValidationError):
        AuditLogEntry(**{**_VALID_ENTRY_KWARGS, field_name: value})


@requires_guarded_postgres
def test_get_audit_logs_requires_admin_role(audit_db, audit_request):
    with audit_db() as db:
        with pytest.raises(HTTPException) as exc_info:
            get_audit_logs(
                request=audit_request(),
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


@requires_guarded_postgres
def test_get_audit_logs_returns_paginated_results(audit_db, audit_request):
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

        result = get_audit_logs(
            request=audit_request(),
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


@requires_guarded_postgres
@pytest.mark.parametrize(
    ("column", "matching", "other", "filter_arg"),
    [
        pytest.param("actor", "filter-me", "someone-else", "actor_filter", id="actor"),
        pytest.param("action", "update", "create", "action", id="action"),
        pytest.param("target_type", "upload", "metric", "target_type", id="target_type"),
    ],
)
def test_get_audit_logs_filters_by_column(
    audit_db, column, matching, other, filter_arg, audit_request
):
    filters = {
        "actor_filter": None,
        "action": None,
        "target_type": None,
        filter_arg: matching,
    }

    with audit_db() as db:
        _insert_audit_log(db, target_id="1", **{column: matching})
        _insert_audit_log(db, target_id="2", **{column: other})

        result = get_audit_logs(
            request=audit_request(),
            target_id=None,
            from_date=None,
            to_date=None,
            limit=50,
            offset=0,
            response_format=None,
            actor=_make_principal(admin=True),
            db=db,
            **filters,
        )

    assert result.total == 1
    assert getattr(result.logs[0], column) == matching


def _check_constraint_values(database_url: str, constraint: str) -> set[str]:
    """Read the varchar members of one CHECK constraint on the audit_logs parent."""
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            definition = connection.execute(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname = :name AND conrelid = 'public.audit_logs'::regclass"
                ),
                {"name": constraint},
            ).scalar_one()
    finally:
        engine.dispose()
    return set(re.findall(r"'([^']+)'::character varying", definition))


@pytest.mark.integration
@pytest.mark.parametrize(
    ("constraint", "enum_type"),
    [
        pytest.param("audit_logs_action_check", AuditAction, id="action"),
        pytest.param("audit_logs_target_type_check", TargetType, id="target_type"),
    ],
)
def test_audit_check_constraint_matches_enum_values(guarded_database, constraint, enum_type):
    """Read from the migrated database, not the frozen baseline, so appended revisions count."""
    values = _check_constraint_values(guarded_database.database_url, constraint)
    assert values == {member.value for member in enum_type}


@pytest.mark.parametrize(
    "query",
    [
        pytest.param("action=bogus", id="action"),
        pytest.param("target_type=bogus", id="target_type"),
    ],
)
def test_get_audit_logs_rejects_invalid_filter_over_http(query: str):
    with _audit_validation_client() as client:
        response = client.get(f"/api/audit-logs?{query}")

    assert response.status_code == 422


@requires_guarded_postgres
def test_get_audit_logs_filters_by_date_range(audit_db, audit_request):
    base_time = datetime.now(timezone.utc).replace(day=12, hour=9, minute=0, second=0)

    with audit_db() as db:
        _insert_audit_log(db, target_id="1", event_time=base_time)
        _insert_audit_log(db, target_id="2", event_time=base_time + timedelta(hours=2))

        result = get_audit_logs(
            request=audit_request(),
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


@requires_guarded_postgres
@pytest.mark.asyncio
async def test_get_audit_logs_csv_export(audit_db, audit_request):
    with audit_db() as db:
        _insert_audit_log(
            db,
            actor="csv-actor",
            action="create",
            target_type="upload",
            target_id="upload-1",
        )

        response = get_audit_logs(
            request=audit_request(),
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
    assert "workspace_id" in body.splitlines()[0]


@requires_guarded_postgres
@pytest.mark.acceptance
def test_audit_log_update_and_delete_fail_for_app_role(audit_db):
    with audit_db() as db:
        row = _insert_audit_log(db, target_id="immutable-1")

    with _temporary_app_role(audit_db) as app_role_dsn:
        with psycopg.connect(app_role_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO audit_logs (actor, action, target_type) "
                    "VALUES ('app-role', 'create', 'run')"
                )
                with pytest.raises(psycopg.Error, match="permission denied"):
                    cur.execute(
                        "UPDATE audit_logs SET actor = 'tampered' WHERE id = %s",
                        (row.id,),
                    )
                with pytest.raises(psycopg.Error, match="permission denied"):
                    cur.execute("DELETE FROM audit_logs WHERE id = %s", (row.id,))

    with audit_db() as db:
        assert sorted(entry.actor for entry in db.query(AuditLog)) == ["app-role", "seed-actor"]


@requires_guarded_postgres
def test_an_open_audited_transaction_does_not_hold_back_another_append(audit_db):
    with audit_db() as holder, audit_db() as other:
        log_event(
            holder,
            ctx=_ctx("svc-open"),
            action=AuditAction.CREATE,
            target_type=TargetType.RUN,
            target_id="open-1",
            strict=True,
        )
        other.execute(text("SET LOCAL lock_timeout = '1s'"))
        log_event(
            other,
            ctx=_ctx("svc-committed"),
            action=AuditAction.CREATE,
            target_type=TargetType.RUN,
            target_id="committed-1",
            strict=True,
        )
        other.commit()
        holder.rollback()

    with audit_db() as db:
        assert [entry.target_id for entry in db.query(AuditLog)] == ["committed-1"]


@requires_guarded_postgres
def test_app_role_repair_keeps_audit_logs_append_only(audit_db):
    with _temporary_app_role(audit_db) as app_role_dsn:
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



def test_middleware_sets_request_context_and_header():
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
    app = FastAPI()
    app.add_middleware(AuditContextMiddleware)

    @app.get("/ok")
    async def _ok(request: Request):
        rid = getattr(request.state, "request_id", None)
        return JSONResponse({"has_request_id": rid is not None})

    with TestClient(app) as client:
        response = client.get("/ok")

    assert response.status_code == 200
    assert response.headers["X-Request-ID"]


@requires_guarded_postgres
def test_create_run_event_endpoint_writes_audit_log(requires_postgres, client, monkeypatch):
    api_key = "audit-run-event"
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)
    workspace_id = register_ingest_principal(api_key)
    with SessionLocal() as db:
        run = Run(workspace_id=workspace_id, name="Audit run", status="draft", timezone="UTC")
        db.add(run)
        db.commit()
        run_id = run.id
        actor_name = db.query(ServicePrincipal.name).filter_by(api_key_hash=api_key_hash).scalar()

    payload = RunEventCreate(
        event_type="note",
        event_ts_utc=datetime.now(timezone.utc),
        description="Audit trail test",
    ).model_dump(mode="json")

    response = client.post(
        f"/api/runs/{run_id}/events",
        json=payload,
        headers={"X-Api-Key": api_key, "Idempotency-Key": f"audit-event-{run_id}"},
    )

    assert response.status_code == 201, response.text
    event_id = response.json()["result"]["id"]

    with SessionLocal() as db:
        audit_row = (
            db.query(AuditLog)
            .filter(
                AuditLog.target_type == "run_event",
                AuditLog.target_id == event_id,
                AuditLog.action == "create",
            )
            .one()
        )

    assert audit_row.actor == actor_name
    assert audit_row.after_json["run_id"] == str(run_id)
    assert audit_row.request_id is not None


def test_resolve_audit_actor_name_falls_back_when_not_strict():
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
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "true")
        with pytest.raises(ValueError, match="Cannot resolve"):
            resolve_audit_actor_name(object(), context="metric audit")


def test_resolve_audit_actor_name_strict_override_true():
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "false")
        with pytest.raises(ValueError, match="Cannot resolve"):
            resolve_audit_actor_name(None, context="revision", strict=True)


def test_resolve_audit_actor_name_strict_override_false():
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("AUDIT_STRICT", "true")
        result = resolve_audit_actor_name(None, context="revision", strict=False)
        assert result == "unknown"


def test_normalize_json_payload_returns_none_for_none():
    assert _normalize_json_payload(None) is None


def test_normalize_json_payload_passes_small_payload():
    payload = {"key": "value", "num": 42}
    result = _normalize_json_payload(payload)
    assert result == {"key": "value", "num": 42}


def test_normalize_json_payload_sorts_keys():
    result = _normalize_json_payload({"z": 1, "a": 2})
    assert list(result.keys()) == ["a", "z"]


def test_normalize_json_payload_truncates_oversized_payload():
    large = {"data": "x" * (MAX_PAYLOAD_BYTES + 1000)}
    result = _normalize_json_payload(large)
    assert result["_truncated"] is True
    assert result["original_length"] > MAX_PAYLOAD_BYTES
    serialized = json.dumps(result, sort_keys=True).encode("utf-8")
    assert len(serialized) <= MAX_PAYLOAD_BYTES


def test_normalize_json_payload_drops_preview_for_massive_payload():
    massive = {"d": "x" * (MAX_PAYLOAD_BYTES * 10)}
    result = _normalize_json_payload(massive)
    assert result["_truncated"] is True
    serialized = json.dumps(result, sort_keys=True).encode("utf-8")
    assert len(serialized) <= MAX_PAYLOAD_BYTES


def test_normalize_json_payload_uses_default_str():
    payload = {"ts": datetime(2025, 1, 1, tzinfo=timezone.utc)}
    result = _normalize_json_payload(payload)
    assert result["ts"] == "2025-01-01 00:00:00+00:00"


class _FakePrincipal:
    display_name = "Alice"


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        pytest.param(_FakePrincipal(), "Alice", id="display_name"),
        pytest.param("svc-ingest", "svc-ingest", id="string"),
    ],
)
def test_resolve_audit_actor_name_happy_path(candidate: object, expected: str):
    assert resolve_audit_actor_name(candidate) == expected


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
        pytest.param(None, True, id="unset"),
    ],
)
def test_is_strict_env_var_parsing(env_value: str | None, expected: bool):
    with pytest.MonkeyPatch.context() as monkeypatch:
        if env_value is None:
            monkeypatch.delenv("AUDIT_STRICT", raising=False)
        else:
            monkeypatch.setenv("AUDIT_STRICT", env_value)
        assert _is_strict() is expected
