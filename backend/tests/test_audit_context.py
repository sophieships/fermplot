"""Tests for transport-neutral audit context values."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.domain import AuditAction, AuditLog
from app.services.audit import log_event
from app.services.audit_context import AuditContext


@pytest.fixture
def curation_request(http_request):
    request = http_request(
        "POST",
        "/api/curation/measurements/mark-invalid",
        headers=[(b"user-agent", b"pytest-agent")],
        client_ip="127.0.0.21",
        request_id="req-123",
        user_agent="pytest-state-agent",
    )
    request.state.client_ip = "127.0.0.99"
    return request


def test_from_request_resolves_actor_and_http_metadata(curation_request, principal_factory):
    ctx = AuditContext.from_request(curation_request, principal_factory(display_name="Curator"))

    assert ctx.actor_name == "Curator"
    assert ctx.source == "http"
    assert ctx.ip_address == "127.0.0.99"
    assert ctx.user_agent == "pytest-state-agent"
    assert ctx.request_id == "req-123"


def test_from_worker_uses_actor_and_job_trace_id():
    job_id = uuid4()
    ctx = AuditContext.from_worker("worker-user", job_id=job_id)

    assert ctx.actor_name == "worker-user"
    assert ctx.source == "worker"
    assert ctx.request_id == f"worker:{job_id}"
    assert ctx.ip_address is None
    assert ctx.user_agent is None


def test_system_context_uses_system_actor():
    ctx = AuditContext.system()

    assert ctx.actor_name == "system"
    assert ctx.source == "system"
    assert ctx.request_id is None


@pytest.mark.integration
@pytest.mark.core
def test_worker_audit_row_matches_http_business_payload_except_context_metadata(
    curation_request, principal_factory, guarded_database
):
    target_id = str(uuid4())
    http_ctx = AuditContext.from_request(
        curation_request, principal_factory(display_name="same-actor")
    )
    worker_ctx = AuditContext.from_worker("same-actor", job_id=uuid4())

    payload = {"status": "created", "target": target_id}
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            for ctx in (http_ctx, worker_ctx):
                log_event(
                    db,
                    ctx=ctx,
                    action=AuditAction.CREATE,
                    target_type="ingestion_job",
                    target_id=target_id,
                    after=payload,
                )
            http_row, worker_row = db.scalars(select(AuditLog).order_by(AuditLog.id)).all()
    finally:
        engine.dispose()

    assert (http_row.request_id, worker_row.request_id) == ("req-123", worker_ctx.request_id)
    assert http_ctx.source == "http"
    assert worker_ctx.source == "worker"
    assert http_row.actor == worker_row.actor == "same-actor"
    assert http_row.action == worker_row.action == "create"
    assert http_row.target_type == worker_row.target_type == "ingestion_job"
    assert http_row.target_id == worker_row.target_id == target_id
    assert http_row.after_json == worker_row.after_json == payload
