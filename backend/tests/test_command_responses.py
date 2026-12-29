"""Command refusals render their envelopes and the shared transport keeps retained receipts."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import command_routes
from app.api.experiment_commands import experiment_command_response
from app.api.refusals import refusal_handler
from app.auth import apply_receipt_headers
from app.kernel.refusals import (
    PreconditionFailedError,
    PreconditionRequiredError,
    Refusal,
    RefusalKind,
)
from app.models.domain import AuditLog, CommandReceipt, Experiment
from app.schemas.artifacts import ArtifactReceiptRead, ArtifactResultRead
from app.schemas.experiments import ExperimentCreate
from app.services.command_receipts import (
    CommandOutcome,
    CommandRequest,
    IdempotencyKeyMismatchError,
)
from app.services.command_transactions import CommandBusyError, InputsChanged
from app.services.experiments import create_experiment
from app.services.scientific_catalog import CatalogueEpochChanged
from tests.planning_fixtures import planning as planning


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


def _create_command(**fields):
    return CommandRequest(
        operation="experiment.create",
        idempotency_key="create-01",
        path={},
        body=ExperimentCreate(
            name="pH screen", experiment_type="optimization", **fields
        ).model_dump(mode="json"),
    )


def _as_technician(actor):
    workspace = actor.active_workspace.model_copy(update={"role": "technician"})
    return actor.model_copy(update={"active_workspace": workspace})


@pytest.mark.integration
@pytest.mark.core
def test_runner_applies_its_gates_and_attributes_the_request(planning, http_request, monkeypatch):
    _, engine, actor = planning
    request = http_request(
        headers=[(b"user-agent", b"probe")], client_ip="192.0.2.1", request_id="request-123"
    )
    calls = []

    with Session(engine) as db:

        def handler(context):
            calls.append("handler")
            return create_experiment(db, context)

        def run(actor):
            return command_routes.run_scoped_command(
                request,
                db,
                actor,
                _create_command(),
                handler=handler,
                check_visibility=lambda: calls.append("visibility"),
                minimum_role="scientist",
                capability="artifacts",
            )

        with pytest.raises(HTTPException) as forbidden:
            run(_as_technician(actor))
        assert (forbidden.value.status_code, calls) == (403, [])

        monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "false")
        with pytest.raises(HTTPException) as disabled:
            run(actor)
        assert disabled.value.detail == {
            "code": "capability_unavailable",
            "capability": "artifacts",
        }
        assert calls == ["visibility"]

        monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")
        outcome = run(actor)
        assert calls == ["visibility", "visibility", "handler"]

        audit = db.scalars(select(AuditLog).where(AuditLog.receipt_id == outcome.receipt.id)).one()
        assert (audit.actor, audit.principal_id) == ("Developer", actor.id)
        assert (audit.ip_address, audit.user_agent, audit.request_id) == (
            "192.0.2.1",
            "probe",
            "request-123",
        )


@pytest.mark.integration
@pytest.mark.core
def test_experiment_commands_check_references_then_design_before_the_default_handler(
    planning, http_request
):
    _, engine, actor = planning
    design_checks = []

    with Session(engine) as db:

        def run(command, experiment_id=None, *, actor=actor, design_refuses=False):
            def design_visibility():
                design_checks.append(command.operation)
                if design_refuses:
                    raise HTTPException(409, detail="design refused")

            response = Response()
            receipt = experiment_command_response(
                http_request(),
                response,
                db,
                actor,
                command,
                experiment_id,
                design_visibility=design_visibility,
            )
            return receipt, response

        def refusal(*args, **kwargs):
            with pytest.raises(HTTPException) as refused:
                run(*args, **kwargs)
            return refused.value.status_code

        assert refusal(_create_command(), actor=_as_technician(actor)) == 403
        assert refusal(_create_command(predecessor_id=uuid4()), design_refuses=True) == 404
        assert design_checks == []
        assert refusal(_create_command(), design_refuses=True) == 409
        assert design_checks == ["experiment.create"]
        assert db.scalar(select(func.count()).select_from(Experiment)) == 0

        created, response = run(_create_command())
        experiment_id = created.result.id
        assert (created.result.record_revision, created.result.context_revision) == ("1", "1")
        assert response.headers["etag"] == f'"experiment:{experiment_id}:1"'
        assert response.headers["location"] == f"/api/experiments/{experiment_id}"
        assert "command-replayed" not in response.headers

        replayed, response = run(_create_command())
        assert replayed == created
        assert response.headers["etag"] == f'"experiment:{experiment_id}:1"'
        assert response.headers["location"] == f"/api/experiments/{experiment_id}"
        assert response.headers["command-replayed"] == "true"

        def update(**body):
            return CommandRequest(
                operation="experiment.update",
                idempotency_key="update-01",
                path={"experiment_id": str(experiment_id)},
                body=body,
                precondition=f'"experiment:{experiment_id}:1"',
            )

        design_checks.clear()
        assert refusal(update(name="Renamed"), uuid4(), design_refuses=True) == 404
        hidden = update(predecessor_id=str(uuid4()))
        assert refusal(hidden, experiment_id, design_refuses=True) == 404
        assert design_checks == []
        assert refusal(update(name="Renamed"), experiment_id, design_refuses=True) == 409

        updated, response = run(update(name="Renamed"), experiment_id)
        assert updated.result.id == experiment_id
        assert (updated.result.record_revision, updated.result.context_revision) == ("2", "1")
        assert response.headers["etag"] == f'"experiment:{experiment_id}:2"'
        assert "location" not in response.headers
        db.expire_all()
        assert db.get_one(Experiment, experiment_id).name == "Renamed"
