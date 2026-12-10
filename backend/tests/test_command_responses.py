"""Command refusals render their envelopes and the shared transport keeps retained receipts."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

from app.api import command_routes
from app.api.refusals import refusal_handler
from app.core.commands import apply_receipt_headers
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import CommandReceipt
from app.schemas.artifacts import ArtifactReceiptRead, ArtifactResultRead
from app.services.command_receipts import (
    CommandOutcome,
    IdempotencyKeyMismatchError,
    PreconditionFailedError,
    PreconditionRequiredError,
)
from app.services.command_transactions import CommandBusyError, InputsChanged
from app.services.scientific_catalog import CatalogueEpochChanged


@pytest.mark.parametrize(
    "error,status,detail,headers",
    [
        (CommandBusyError(), 409, {"code": "command_busy"}, {"retry-after": "1"}),
        (IdempotencyKeyMismatchError(), 409, {"code": "idempotency_key_mismatch"}, {}),
        (PreconditionRequiredError(), 428, {"code": "precondition_required"}, {}),
        (
            PreconditionFailedError(current_record_revision=19, etag='"retained"'),
            412,
            {"code": "precondition_failed", "current_record_revision": "19", "etag": '"retained"'},
            {},
        ),
        (
            CatalogueEpochChanged(),
            409,
            {"code": "scientific_catalogue_changed"},
            {"retry-after": "1"},
        ),
        (InputsChanged(), 409, {"code": "inputs_changed"}, {"retry-after": "1"}),
    ],
)
def test_command_refusals_render_their_envelopes(error, status, detail, headers):
    app = FastAPI(exception_handlers={Refusal: refusal_handler})

    @app.post("/probe")
    def probe():
        raise error

    response = TestClient(app).post("/probe")
    assert (response.status_code, response.json()) == (status, {"detail": detail})
    assert {
        name: value
        for name, value in response.headers.items()
        if name not in {"content-length", "content-type"}
    } == headers


def test_a_refusal_message_is_in_the_body_and_names_the_exception():
    refusal = Refusal(RefusalKind.INVALID, "unknown_unit", message="Unknown unit 'g/Z'", unit="g/Z")
    assert refusal.status == 422
    assert refusal.detail == {
        "code": "unknown_unit",
        "message": "Unknown unit 'g/Z'",
        "unit": "g/Z",
    }
    assert str(refusal) == "Unknown unit 'g/Z'"
    assert str(Refusal(RefusalKind.INVALID, "invalid_cursor")) == "invalid_cursor"


@pytest.mark.core
def test_a_refusal_detail_starts_with_its_own_code_over_a_context_code():
    refusal = Refusal(
        RefusalKind.CONFLICT,
        "species_name_taken",
        detail_fields={"name": "Dextrose", "code": "context_code"},
    )
    assert isinstance(refusal.detail, dict)
    assert list(refusal.detail.items()) == [("code", "species_name_taken"), ("name", "Dextrose")]


def _receipt():
    return CommandReceipt(
        id=uuid4(),
        operation="artifact.create",
        idempotency_key="command-key",
        status_code=201,
        committed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        result_kind="artifact",
        result_id=uuid4(),
        result_record_revision=7,
    )


def test_versioned_receipt_projects_retained_reference_and_replay():
    receipt = _receipt()
    response = Response()
    result = command_routes.versioned_command_response(
        response,
        CommandOutcome(receipt, replayed=True),
        ArtifactReceiptRead,
        ArtifactResultRead,
        location=f"/api/artifacts/{receipt.result_id}",
    )
    assert isinstance(result, ArtifactReceiptRead)
    assert result.model_dump() == {
        "receipt_id": receipt.id,
        "operation": receipt.operation,
        "idempotency_key": receipt.idempotency_key,
        "status_code": 201,
        "committed_at": receipt.committed_at,
        "result": {"kind": "artifact", "id": receipt.result_id, "record_revision": "7"},
    }
    assert response.status_code == 201
    assert response.headers["etag"] == f'"artifact:{receipt.result_id}:7"'
    assert response.headers["command-replayed"] == "true"
    assert response.headers["command-receipt-id"] == str(receipt.id)
    assert response.headers["location"] == f"/api/artifacts/{receipt.result_id}"
    assert response.headers["cache-control"] == "private, no-store"


def test_receipt_headers_allow_current_etag_without_replay_marker():
    response = Response()
    apply_receipt_headers(response, _receipt(), etag='"response_job:current:12"')
    assert response.headers["etag"] == '"response_job:current:12"'
    assert "command-replayed" not in response.headers
    assert "location" not in response.headers


def test_runner_forwards_transaction_callbacks_and_request_attribution(monkeypatch):
    request = Request(
        {"type": "http", "headers": [(b"user-agent", b"probe")], "client": ("192.0.2.1", 1234)}
    )
    request.state.request_id = "request-123"
    actor = SimpleNamespace(display_name="Recorded actor")
    db, command, handler, visibility, outcome = (object() for _ in range(5))
    captured = {}

    def execute(session, **kwargs):
        assert session is db
        captured.update(kwargs)
        return outcome

    monkeypatch.setattr(command_routes, "_execute_command", execute)
    assert (
        command_routes.run_scoped_command(
            request,
            db,
            actor,
            command,
            handler=handler,
            check_visibility=visibility,
            minimum_role="technician",
            capability="artifacts",
        )
        is outcome
    )
    audit = captured.pop("audit")
    assert captured == {
        "actor": actor,
        "request": command,
        "handler": handler,
        "check_visibility": visibility,
        "minimum_role": "technician",
        "capability": "artifacts",
    }
    assert (
        audit.actor_name,
        audit.source,
        audit.ip_address,
        audit.user_agent,
        audit.request_id,
    ) == (
        "Recorded actor",
        "http",
        "192.0.2.1",
        "probe",
        "request-123",
    )


@pytest.mark.parametrize("creating", [False, True])
def test_experiment_visibility_order_and_default_handler(monkeypatch, creating):
    from app.api import experiment_commands

    workspace_id, experiment_id = uuid4(), None if creating else uuid4()
    receipt = _receipt()
    receipt.result_kind = "experiment"
    receipt.result_context_revision = 3
    events = []
    command = SimpleNamespace(body={"name": "example"})
    monkeypatch.setattr(
        experiment_commands, "active_workspace", lambda actor: SimpleNamespace(id=workspace_id)
    )
    monkeypatch.setattr(
        experiment_commands,
        "visible_experiment",
        lambda db, workspace, experiment: events.append("experiment"),
    )
    monkeypatch.setattr(
        experiment_commands,
        "check_references",
        lambda db, workspace, body: events.append("references"),
    )
    monkeypatch.setattr(
        experiment_commands, "create_experiment", lambda db, context: events.append("create")
    )
    monkeypatch.setattr(
        experiment_commands,
        "update_experiment",
        lambda db, context, experiment: events.append("update"),
    )

    def run(*args, **kwargs):
        assert kwargs["minimum_role"] == "scientist"
        kwargs["check_visibility"]()
        kwargs["handler"](object())
        return CommandOutcome(receipt, replayed=True)

    monkeypatch.setattr(experiment_commands, "run_scoped_command", run)
    response = Response()
    result = experiment_commands.experiment_command_response(
        object(),
        response,
        object(),
        object(),
        command,
        experiment_id,
        design_visibility=lambda: events.append("design"),
    )
    assert events == (
        ["references", "design", "create"]
        if creating
        else ["experiment", "references", "design", "update"]
    )
    assert result.result.context_revision == "3"
    assert response.headers["etag"] == f'"experiment:{receipt.result_id}:7"'
    assert response.headers["location"] == f"/api/experiments/{receipt.result_id}"
    assert response.headers["command-replayed"] == "true"
