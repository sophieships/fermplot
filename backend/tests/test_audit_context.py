"""Tests for transport-neutral audit context values."""

from __future__ import annotations

from uuid import uuid4

from starlette.requests import Request

from app.models.domain import AuditAction, AuditLog
from app.schemas.auth import Principal
from app.services.audit import log_event
from app.services.audit_context import AuditContext


class FakeAuditDb:
    """Collect audit rows staged by log_event."""

    def __init__(self):
        self.rows: list[AuditLog] = []

    def execute(self, statement) -> None:
        self.rows.append(AuditLog(**statement.compile().params))

    def flush(self) -> None:
        return None


def _request() -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/curation/measurements/mark-invalid",
        "headers": [(b"user-agent", b"pytest-agent")],
        "query_string": b"",
        "client": ("127.0.0.21", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    request = Request(scope)
    request.state.request_id = "req-123"
    request.state.client_ip = "127.0.0.99"
    request.state.user_agent = "pytest-state-agent"
    return request


def _principal(name: str = "Curator") -> Principal:
    return Principal(
        id=uuid4(),
        display_name=name,
        principal_type="service",
        roles=["admin"],
    )


def test_from_request_resolves_actor_and_http_metadata():
    """HTTP contexts should capture actor and middleware metadata."""
    ctx = AuditContext.from_request(_request(), _principal())

    assert ctx.actor_name == "Curator"
    assert ctx.source == "http"
    assert ctx.ip_address == "127.0.0.99"
    assert ctx.user_agent == "pytest-state-agent"
    assert ctx.request_id == "req-123"


def test_from_worker_uses_actor_and_job_trace_id():
    """Worker contexts should carry actor identity without FastAPI request state."""
    job_id = uuid4()
    ctx = AuditContext.from_worker("worker-user", job_id=job_id)

    assert ctx.actor_name == "worker-user"
    assert ctx.source == "worker"
    assert ctx.request_id == f"worker:{job_id}"
    assert ctx.ip_address is None
    assert ctx.user_agent is None


def test_system_context_uses_system_actor():
    """System contexts should not need an external actor."""
    ctx = AuditContext.system()

    assert ctx.actor_name == "system"
    assert ctx.source == "system"
    assert ctx.request_id is None


def test_worker_audit_row_matches_http_business_payload_except_context_metadata():
    """Worker audit rows should retain the same business payload shape as HTTP rows."""
    target_id = str(uuid4())
    http_ctx = AuditContext.from_request(_request(), _principal("same-actor"))
    worker_ctx = AuditContext.from_worker("same-actor", job_id=uuid4())

    http_db = FakeAuditDb()
    worker_db = FakeAuditDb()
    payload = {"status": "created", "target": target_id}

    for db, ctx in ((http_db, http_ctx), (worker_db, worker_ctx)):
        log_event(
            db,
            ctx=ctx,
            action=AuditAction.CREATE,
            target_type="ingestion_job",
            target_id=target_id,
            after=payload,
        )

    http_row = http_db.rows[0]
    worker_row = worker_db.rows[0]
    assert http_ctx.source == "http"
    assert worker_ctx.source == "worker"
    assert http_row.actor == worker_row.actor == "same-actor"
    assert http_row.action == worker_row.action == "create"
    assert http_row.target_type == worker_row.target_type == "ingestion_job"
    assert http_row.target_id == worker_row.target_id == target_id
    assert http_row.after_json == worker_row.after_json == payload
