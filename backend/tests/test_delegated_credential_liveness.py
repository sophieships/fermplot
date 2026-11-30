"""Delegated credential liveness is one predicate on the database clock, at every check."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.services.command_receipts import CommandContext, CommandRequest, CommandResult
from tests.delegated_fixtures import (
    FIRST_RUN,
    HUMAN,
    _bearer,
    borrowed_principal,
    seed_credential,
)
from tests.delegated_fixtures import (
    delegated as delegated,
)

pytestmark = [pytest.mark.core, pytest.mark.integration]

_REQUEST = Request({"type": "http", "headers": [], "client": None})


def _run_command(db: Session, principal, key: str, handler) -> None:
    run_scoped_command(
        _REQUEST,
        db,
        principal,
        CommandRequest(operation="run.update", idempotency_key=key, path={}, body={}),
        handler=handler,
        check_visibility=lambda: None,
        minimum_role="viewer",
        capability=None,
    )


def test_a_delegation_that_lapses_between_admission_and_commit_commits_nothing(delegated):
    _, engine = delegated
    _, credential = seed_credential(engine, "statement_timestamp() + interval '1 second'")
    borrowed = borrowed_principal(credential, ["data:read"])
    key = f"lapse-{uuid4()}"
    admitted = []

    def outlive_the_credential(context: CommandContext) -> CommandResult:
        admitted.append(context.receipt_id)
        db.execute(
            text(
                "SELECT pg_sleep(extract(epoch FROM expires_at - clock_timestamp()) + 0.05)"
                " FROM delegated_credentials WHERE id = :id"
            ),
            {"id": UUID(credential["id"])},
        )
        return CommandResult(
            status_code=200,
            result_kind="run",
            result_id=FIRST_RUN,
            record_revision=None,
            context_revision=None,
        )

    with Session(engine) as db, pytest.raises(HTTPException) as refused:
        _run_command(db, borrowed, key, outlive_the_credential)

    assert len(admitted) == 1
    assert (refused.value.status_code, refused.value.detail) == (
        401,
        {"code": "credential_revoked"},
    )
    with Session(engine) as db:
        receipts = db.execute(
            text("SELECT count(*) FROM command_receipts WHERE idempotency_key = :key"),
            {"key": key},
        ).scalar_one()
    assert receipts == 0


def test_a_delegation_lapsed_on_the_database_clock_is_refused_and_listed_expired(delegated):
    client, engine = delegated
    secret, credential = seed_credential(engine, "statement_timestamp() + interval '1 millisecond'")

    refused = client.get("/api/runs", headers=_bearer(secret))
    listed = client.get("/api/api-tokens", headers=HUMAN)

    assert refused.status_code == 401
    assert refused.json()["detail"] == {"code": "invalid_token"}
    statuses = {row["id"]: row["status"] for row in listed.json()["credentials"]}
    assert statuses[credential["id"]] == "expired"
