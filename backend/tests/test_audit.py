"""Audit logging service, API and append-only privilege tests."""

from __future__ import annotations

import csv
import io
import json
import re
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import psycopg
import psycopg.sql
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.api.endpoints import audit as audit_endpoints
from app.api.endpoints.audit import get_audit_logs, get_workspace_audit_logs
from app.auth import require_auth
from app.core.digests import sha256_hex
from app.core.rate_limit import limiter
from app.db.app_role import ensure_app_role
from app.db.database import SessionLocal, get_db
from app.middleware.audit_context import AuditContextMiddleware
from app.models.domain import AuditAction, AuditLog, ChangeReason, TargetType
from app.models.runs import Run
from app.schemas.audit import AuditLogEntry
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.runs import RunEventCreate
from app.services import export_audit
from app.services.audit import (
    MAX_PAYLOAD_BYTES,
    _is_strict,
    _normalize_json_payload,
    audit_log_export_payload,
    log_event,
    resolve_audit_actor_name,
    stage_required_audit,
)
from app.services.audit_context import AuditContext
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, ingest_session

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
    workspace_id=None,
    principal_id=None,
    receipt_id=None,
) -> AuditLog:
    audit_log = AuditLog(
        event_time=event_time or datetime.now(timezone.utc),
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        before_json=before_json,
        after_json=after_json,
        workspace_id=workspace_id,
        principal_id=principal_id,
        receipt_id=receipt_id,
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
        assert row.ip_address is None
        assert row.user_agent is None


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
        expected_sha256 = sha256_hex(
            json.dumps(oversized, default=str, sort_keys=True).encode("utf-8")
        )
        assert row.before_json["_truncated"] is True
        assert row.after_json["_truncated"] is True
        assert row.before_json["original_sha256"] == expected_sha256
        assert row.after_json["original_sha256"] == expected_sha256
        assert len(json.dumps(row.before_json, sort_keys=True)) <= MAX_PAYLOAD_BYTES
        assert len(json.dumps(row.after_json, sort_keys=True)) <= MAX_PAYLOAD_BYTES


@requires_guarded_postgres
@pytest.mark.core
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
        monkeypatch.setenv("ENV", "development")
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
        monkeypatch.setenv("ENV", "development")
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
        monkeypatch.setenv("ENV", "development")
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
        monkeypatch.setenv("ENV", "development")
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
        AuditLogEntry.model_validate({**_VALID_ENTRY_KWARGS, field_name: value})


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
        pytest.param("chk_audit_logs_change_reason", ChangeReason, id="change_reason"),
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
        pytest.param("change_reason=bogus", id="change_reason"),
        pytest.param("format=xml", id="format"),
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
            db=db,
        )

    assert result.total == 1
    assert result.logs[0].target_id == "2"


@requires_guarded_postgres
@pytest.mark.asyncio
async def test_get_audit_logs_csv_export(audit_db, audit_request):
    principal_id = uuid4()
    receipt_id = uuid4()
    with audit_db() as db:
        _insert_audit_log(
            db,
            actor="csv-actor",
            action="create",
            target_type="upload",
            target_id="upload-1",
            principal_id=principal_id,
            receipt_id=receipt_id,
        )

        platform_admin = _make_principal(admin=True)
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
            actor=platform_admin,
            db=db,
        )

    body = await _streaming_body(response)
    assert response.media_type.startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(body)))
    assert len(rows) == 1
    assert rows[0]["actor"] == "csv-actor"
    assert rows[0]["principal_id"] == str(principal_id)
    assert rows[0]["receipt_id"] == str(receipt_id)
    assert "workspace_id" in body.splitlines()[0]

    with audit_db() as db:
        export_row = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == AuditAction.EXPORT,
                AuditLog.target_type == TargetType.SYSTEM_COMMAND.value,
                AuditLog.target_id == "audit_logs",
            )
            .one()
        )
        assert export_row.principal_id == platform_admin.id
        assert export_row.after_json is not None
        assert export_row.after_json["format"] == "csv"


@requires_guarded_postgres
@pytest.mark.asyncio
async def test_get_audit_logs_streams_full_unpaged_csv_and_jsonl(
    audit_db, audit_request, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(audit_endpoints, "AUDIT_EXPORT_BATCH_SIZE", 60)
    base_time = datetime(2026, 7, 18, 9, 0, tzinfo=timezone.utc)
    principal_id = uuid4()
    receipt_id = uuid4()
    row_count = 235
    platform_admin = _make_principal(admin=True)

    with audit_db() as db:
        db.add_all(
            [
                AuditLog(
                    event_time=base_time + timedelta(seconds=index // 3),
                    actor=f"actor-{index}",
                    action=AuditAction.EXPORT,
                    target_type=TargetType.RUN.value,
                    target_id=f"run-{index}",
                    principal_id=principal_id if index % 2 == 0 else None,
                    receipt_id=receipt_id if index % 2 == 0 else None,
                )
                for index in range(row_count)
            ]
        )
        db.commit()

        csv_response = get_audit_logs(
            request=audit_request(),
            actor_filter=None,
            action=None,
            target_type=TargetType.RUN,
            target_id=None,
            from_date=None,
            to_date=None,
            limit=None,
            offset=0,
            response_format="csv",
            actor=platform_admin,
            db=db,
        )
        jsonl_response = get_audit_logs(
            request=audit_request(),
            actor_filter=None,
            action=None,
            target_type=TargetType.RUN,
            target_id=None,
            from_date=None,
            to_date=None,
            limit=None,
            offset=0,
            response_format="jsonl",
            actor=platform_admin,
            db=db,
        )

    csv_rows = list(csv.DictReader(io.StringIO(await _streaming_body(csv_response))))
    assert len(csv_rows) == row_count
    assert [row["target_id"] for row in csv_rows] == [
        f"run-{index}" for index in reversed(range(row_count))
    ]
    assert csv_rows[0]["principal_id"] == str(principal_id)
    assert csv_rows[0]["receipt_id"] == str(receipt_id)
    assert csv_rows[1]["principal_id"] == ""
    assert csv_rows[1]["receipt_id"] == ""

    assert jsonl_response.media_type.startswith("application/x-ndjson")
    jsonl_rows = [json.loads(line) for line in (await _streaming_body(jsonl_response)).splitlines()]
    assert len(jsonl_rows) == row_count
    assert [row["target_id"] for row in jsonl_rows] == [
        f"run-{index}" for index in reversed(range(row_count))
    ]
    assert jsonl_rows[0]["principal_id"] == str(principal_id)
    assert jsonl_rows[0]["receipt_id"] == str(receipt_id)
    assert jsonl_rows[1]["principal_id"] is None
    assert jsonl_rows[1]["receipt_id"] is None


@requires_guarded_postgres
@pytest.mark.acceptance
@pytest.mark.core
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
@pytest.mark.core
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


@requires_guarded_postgres
def test_create_run_event_endpoint_writes_audit_log(requires_postgres, client):
    actor_name = "Audit run author"
    auth = ingest_session(name=actor_name)
    with SessionLocal() as db:
        run = Run(
            workspace_id=INGEST_WORKSPACE_ID, name="Audit run", status="draft", timezone="UTC"
        )
        db.add(run)
        db.commit()
        run_id = run.id

    payload = RunEventCreate(
        event_type="note",
        event_ts_utc=datetime.now(timezone.utc),
        description="Audit trail test",
    ).model_dump(mode="json")

    response = client.post(
        f"/api/runs/{run_id}/events",
        json=payload,
        headers={
            "Authorization": auth,
            "Idempotency-Key": f"audit-event-{run_id}",
            "X-Real-IP": "192.0.2.14",
            "User-Agent": "Workspace audit browser",
        },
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
    assert audit_row.ip_address == "192.0.2.14"
    assert audit_row.user_agent == "Workspace audit browser"


def test_resolve_audit_actor_name_falls_back_when_not_strict():
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("ENV", "development")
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
        monkeypatch.setenv("ENV", "development")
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


def test_normalize_json_payload_sorts_keys():
    result = _normalize_json_payload({"z": 1, "a": 2})
    assert list(result.keys()) == ["a", "z"]


def test_normalize_json_payload_truncates_oversized_payload():
    large = {"data": "x" * (MAX_PAYLOAD_BYTES + 1000)}
    expected_sha256 = sha256_hex(json.dumps(large, default=str, sort_keys=True).encode("utf-8"))
    result = _normalize_json_payload(large)
    assert result is not None
    assert result["_truncated"] is True
    assert result["original_length"] > MAX_PAYLOAD_BYTES
    assert result["original_sha256"] == expected_sha256
    assert isinstance(result["preview"], str) and result["preview"]
    serialized = json.dumps(result, sort_keys=True).encode("utf-8")
    assert len(serialized) <= MAX_PAYLOAD_BYTES


def test_audit_log_export_payload_serializes_principal_and_receipt_ids():
    workspace_id = uuid4()
    principal_id = uuid4()
    receipt_id = uuid4()
    event_time = datetime(2026, 7, 18, 12, 0, tzinfo=timezone.utc)
    attributed = AuditLog(
        id=11,
        event_time=event_time,
        actor="scientist",
        action=AuditAction.EXPORT,
        target_type=TargetType.RUN.value,
        target_id="run-11",
        before_json=None,
        after_json={"components": ["metadata"]},
        request_id="req-11",
        ip_address="127.0.0.1",
        user_agent="pytest",
        workspace_id=workspace_id,
        principal_id=principal_id,
        receipt_id=receipt_id,
    )
    unattributed = AuditLog(
        id=12,
        event_time=event_time,
        actor="scientist",
        action=AuditAction.EXPORT,
        target_type=TargetType.RUN.value,
        target_id="run-12",
        before_json=None,
        after_json={"components": ["metadata"]},
        request_id="req-12",
        ip_address="127.0.0.1",
        user_agent="pytest",
        workspace_id=None,
        principal_id=None,
        receipt_id=None,
    )

    assert audit_log_export_payload(attributed)["principal_id"] == str(principal_id)
    assert audit_log_export_payload(attributed)["receipt_id"] == str(receipt_id)
    assert audit_log_export_payload(unattributed)["principal_id"] is None
    assert audit_log_export_payload(unattributed)["receipt_id"] is None


def _sqlite_audit_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    actor VARCHAR(255) NOT NULL,
                    action VARCHAR(50) NOT NULL,
                    target_type VARCHAR(50) NOT NULL,
                    target_id VARCHAR(64),
                    before_json JSON,
                    after_json JSON,
                    request_id VARCHAR(64),
                    ip_address VARCHAR(45),
                    user_agent VARCHAR(255),
                    workspace_id CHAR(32),
                    idempotency_key VARCHAR(160),
                    principal_id CHAR(32),
                    receipt_id CHAR(32),
                    change_reason VARCHAR(64),
                    change_reason_note TEXT
                )
                """
            )
        )
    return engine


@pytest.mark.asyncio
async def test_audit_export_streams_unpaged_batches_and_honors_explicit_limit(
    audit_request, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(audit_endpoints, "AUDIT_EXPORT_BATCH_SIZE", 60)

    def run_without_pg_timeouts(db, handler, *, serializer=None):
        result = handler(0.0)
        db.commit()
        return result

    monkeypatch.setattr(export_audit, "execute_bounded_command", run_without_pg_timeouts)
    monkeypatch.setattr("app.services.audit.savepoint", lambda _db: nullcontext())
    engine = _sqlite_audit_engine()
    workspace_a = uuid4()
    workspace_b = uuid4()
    principal_id = uuid4()
    receipt_id = uuid4()
    platform_admin = _make_principal(admin=True)
    base_time = datetime(2026, 7, 18, 9, 0, tzinfo=timezone.utc)
    try:
        with Session(engine) as db:
            rows = [
                AuditLog(
                    event_time=base_time + timedelta(seconds=index // 3),
                    actor=f"actor-{index}",
                    action=AuditAction.EXPORT.value,
                    target_type=TargetType.RUN.value,
                    target_id=f"run-{index}",
                    workspace_id=workspace_a if index < 230 else workspace_b,
                    principal_id=principal_id if index % 3 == 0 else None,
                    receipt_id=receipt_id if index % 5 == 0 else None,
                )
                for index in range(250)
            ]
            db.add_all(rows)
            db.commit()

            all_csv = get_audit_logs(
                request=audit_request(),
                actor_filter=None,
                action=None,
                target_type=TargetType.RUN,
                target_id=None,
                from_date=None,
                to_date=None,
                limit=None,
                offset=0,
                response_format="csv",
                actor=platform_admin,
                db=db,
            )
            bounded_jsonl = get_audit_logs(
                request=audit_request(),
                actor_filter=None,
                action=None,
                target_type=TargetType.RUN,
                target_id=None,
                from_date=None,
                to_date=None,
                limit=10,
                offset=5,
                response_format="jsonl",
                actor=platform_admin,
                db=db,
            )
            workspace_access = WorkspaceAccess(
                id=workspace_a, slug="ws-a", name="Workspace A", role="admin"
            )
            ws_admin = Principal(
                id=uuid4(),
                display_name="ws-admin",
                principal_type="user",
                roles=["admin"],
                workspaces=[workspace_access],
                active_workspace=workspace_access,
            )
            ws_jsonl = get_workspace_audit_logs(
                request=audit_request(path="/api/workspace-audit-logs"),
                actor_filter=None,
                action=None,
                target_type=TargetType.RUN,
                target_id=None,
                from_date=None,
                to_date=None,
                limit=None,
                offset=0,
                response_format="jsonl",
                actor=ws_admin,
                db=db,
            )
            ws_csv_offset = get_workspace_audit_logs(
                request=audit_request(path="/api/workspace-audit-logs"),
                actor_filter=None,
                action=None,
                target_type=TargetType.RUN,
                target_id=None,
                from_date=None,
                to_date=None,
                limit=None,
                offset=220,
                response_format="csv",
                actor=ws_admin,
                db=db,
            )

        csv_rows = list(csv.DictReader(io.StringIO(await _streaming_body(all_csv))))
        assert len(csv_rows) == 250
        assert [row["target_id"] for row in csv_rows] == [
            f"run-{index}" for index in reversed(range(250))
        ]
        assert "principal_id" in csv_rows[0]
        assert "receipt_id" in csv_rows[0]

        bounded_rows = [
            json.loads(line) for line in (await _streaming_body(bounded_jsonl)).splitlines()
        ]
        assert [row["target_id"] for row in bounded_rows] == [
            f"run-{index}" for index in range(244, 234, -1)
        ]

        assert ws_jsonl.media_type.startswith("application/x-ndjson")
        assert 'filename="workspace_audit_logs.jsonl"' in ws_jsonl.headers["Content-Disposition"]
        ws_rows = [json.loads(line) for line in (await _streaming_body(ws_jsonl)).splitlines()]
        assert len(ws_rows) == 230
        assert [row["target_id"] for row in ws_rows] == [
            f"run-{index}" for index in reversed(range(230))
        ]
        assert all(row["workspace_id"] == str(workspace_a) for row in ws_rows)

        ws_tail = list(csv.DictReader(io.StringIO(await _streaming_body(ws_csv_offset))))
        assert [row["target_id"] for row in ws_tail] == [
            f"run-{index}" for index in reversed(range(10))
        ]

        with Session(engine) as db:
            platform_exports = (
                db.query(AuditLog)
                .filter(
                    AuditLog.action == AuditAction.EXPORT.value,
                    AuditLog.target_type == TargetType.SYSTEM_COMMAND.value,
                    AuditLog.target_id == "audit_logs",
                )
                .all()
            )
            workspace_exports = (
                db.query(AuditLog)
                .filter(
                    AuditLog.action == AuditAction.EXPORT.value,
                    AuditLog.target_type == TargetType.WORKSPACE.value,
                    AuditLog.target_id == str(workspace_a),
                    AuditLog.workspace_id == workspace_a,
                )
                .all()
            )
        assert len(platform_exports) == 2
        assert len(workspace_exports) == 2
    finally:
        engine.dispose()


def test_record_export_audit_stages_and_commits_export_row(
    audit_request, monkeypatch: pytest.MonkeyPatch
):
    engine = _sqlite_audit_engine()
    workspace_id = uuid4()
    actor = _make_principal(admin=False)
    long_ua = "fermplot-client/" + ("x" * 320)
    request = audit_request(path="/api/runs/run-42/export")
    request.state.user_agent = long_ua

    def run_without_pg_timeouts(db, handler, *, serializer=None):
        result = handler(0.0)
        db.commit()
        return result

    monkeypatch.setattr(export_audit, "execute_bounded_command", run_without_pg_timeouts)
    monkeypatch.setattr("app.services.audit.savepoint", lambda _db: nullcontext())
    try:
        export_id = export_audit.record_export_audit(
            engine,
            request=request,
            actor=actor,
            target_type=TargetType.RUN,
            target_id="run-42",
            workspace_id=workspace_id,
            parameters={"components": ["metadata"], "filename": "run.zip"},
        )
        with Session(engine) as db:
            row = db.query(AuditLog).one()
        assert row.id == export_id
        assert row.action == AuditAction.EXPORT.value
        assert row.target_type == TargetType.RUN.value
        assert row.target_id == "run-42"
        assert row.workspace_id == workspace_id
        assert row.principal_id == actor.id
        assert row.actor == actor.display_name
        assert row.request_id == request.state.request_id
        assert row.user_agent == long_ua[:255]
        assert row.after_json == {"components": ["metadata"], "filename": "run.zip"}
    finally:
        engine.dispose()


def test_record_export_audit_raises_even_when_audit_strict_is_false(
    audit_request, monkeypatch: pytest.MonkeyPatch
):
    engine = _sqlite_audit_engine()
    actor = _make_principal(admin=False)
    request = audit_request(path="/api/runs/run-42/export")
    monkeypatch.setenv("AUDIT_STRICT", "false")

    def run_without_pg_timeouts(db, handler, *, serializer=None):
        return handler(0.0)

    def fail_insert(_db, _values):
        return False

    monkeypatch.setattr(export_audit, "execute_bounded_command", run_without_pg_timeouts)
    monkeypatch.setattr("app.services.audit.savepoint", lambda _db: nullcontext())
    monkeypatch.setattr("app.services.audit._add_audit_log_row", fail_insert)
    try:
        with pytest.raises(RuntimeError, match="Audit log write rejected"):
            export_audit.record_export_audit(
                engine,
                request=request,
                actor=actor,
                target_type=TargetType.RUN,
                target_id="run-42",
                workspace_id=uuid4(),
                parameters={"components": ["metadata"], "filename": "run.zip"},
            )
    finally:
        engine.dispose()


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
        monkeypatch.setenv("ENV", "development")
        if env_value is None:
            monkeypatch.delenv("AUDIT_STRICT", raising=False)
        else:
            monkeypatch.setenv("AUDIT_STRICT", env_value)
        assert _is_strict() is expected


@pytest.mark.parametrize("env", ["production", None, "staging", ""])
@pytest.mark.parametrize("env_value", ["false", "FALSE", "0", "no", "maybe", ""])
def test_is_strict_refuses_false_outside_development(env: str | None, env_value: str):
    with pytest.MonkeyPatch.context() as monkeypatch:
        if env is None:
            monkeypatch.delenv("ENV", raising=False)
        else:
            monkeypatch.setenv("ENV", env)
        monkeypatch.setenv("AUDIT_STRICT", env_value)
        with pytest.raises(
            RuntimeError,
            match="AUDIT_STRICT=false only allowed when ENV=development",
        ):
            _is_strict()


@pytest.mark.parametrize("env", ["production", None])
@pytest.mark.parametrize("env_value", [None, "true", "1", "yes"])
def test_is_strict_allows_strict_or_unset_outside_development(
    env: str | None, env_value: str | None
):
    with pytest.MonkeyPatch.context() as monkeypatch:
        if env is None:
            monkeypatch.delenv("ENV", raising=False)
        else:
            monkeypatch.setenv("ENV", env)
        if env_value is None:
            monkeypatch.delenv("AUDIT_STRICT", raising=False)
        else:
            monkeypatch.setenv("AUDIT_STRICT", env_value)
        assert _is_strict() is True
