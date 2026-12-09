"""Exercise system response admission, execution and confinement against Postgres."""

from functools import partial
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from psycopg.errors import CheckViolation
from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.core.auth import _resolve_service_principal
from app.core.authorization import assert_live_workspace_authority, require_workspace_role
from app.core.system_identity import system_principal
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    ExperimentResponseResult,
    Job,
    MeasurementType,
    ResponseJobBatch,
    Role,
    Run,
    ScientificStorageBudget,
    ServicePrincipal,
    ServicePrincipalRole,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.experiment_responses import SystemRefreshRequest
from app.services import system_command_audit
from app.services.command_receipts import CommandRequest, replay_command
from app.services.command_transactions import CommandBusyError
from app.services.platform_commands import execute_platform_command
from app.services.system_recompute import execute_system_command
from tests.response_fixtures import (
    _activate_plan,
    _put_responses,
    _recompute,
    _spec,
    _versions,
    publish_next_response,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study
from tests.retained_execution_fixtures import attach_retained_source, retained_run

pytestmark = pytest.mark.integration


def _second_study(study):
    with Session(study.engine) as db:
        workspace_id = uuid4()
        db.add(Workspace(id=workspace_id, slug="second-study", name="Second study"))
        db.flush()
        db.add_all(
            [
                WorkspaceMembership(
                    workspace_id=workspace_id,
                    user_id=study.principal_id,
                    role_id=db.scalar(select(Role.id).where(Role.name == "scientist")),
                ),
                ScientificStorageBudget(
                    workspace_id=workspace_id,
                    retained_limit_bytes=64 * 1024**2,
                    measurement_digest="a" * 64,
                ),
            ]
        )
        db.commit()
    client = study.client
    client.headers["X-Workspace-ID"] = str(workspace_id)
    created = client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Second retained study", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(study.engine) as db:
        run = retained_run(
            db,
            db.get_one(MeasurementType, study.catalogue["metric_id"]),
            name="Second retained run",
            experiment_id=experiment_id,
            workspace_id=workspace_id,
            unit_id=study.catalogue["unit_id"],
        )
        attach_retained_source(db, run, study.root, quota=False)
        run_id = run.id
        db.commit()
    written = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {
                    "label": "Mean",
                    "position": 1,
                    "is_primary": True,
                    "spec": _spec(study.catalogue, "sample_mean:v1"),
                }
            ]
        },
    )
    assert written.status_code == 200, written.text
    version = _versions(client, experiment_id)["Mean"]["active_spec"]["id"]
    selection = {"run_ids": [str(run_id)], "spec_version_ids": [version]}
    admitted = _recompute(client, experiment_id, selection)
    assert admitted.status_code == 202, admitted.text
    return workspace_id, experiment_id, selection


@pytest.mark.core
def test_system_admits_and_publishes_in_two_workspaces(retained_study):
    study = retained_study
    publish_next_response(study)
    second_workspace, second_experiment, second_selection = _second_study(study)
    publish_next_response(study)
    registration = _activate_plan(
        study.engine, study.catalogue, **study.plan, rationale="New approval"
    )
    cause = f"reviewed plan registration {registration}"
    for workspace, experiment, selection in (
        (DEVELOPMENT_SANDBOX_ID, study.experiment_id, study.selection),
        (second_workspace, second_experiment, second_selection),
    ):
        with Session(study.engine) as db:
            request = SystemRefreshRequest(**selection, cause=cause)
            first = execute_system_command(
                db, workspace_id=workspace, experiment_id=experiment, refresh=request
            )
            replay = execute_system_command(
                db, workspace_id=workspace, experiment_id=experiment, refresh=request
            )
            assert replay.replayed and replay.receipt.id == first.receipt.id
        claim = publish_next_response(study)
        with Session(study.engine) as db:
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(WorkspaceMembership)
                    .where(
                        WorkspaceMembership.service_principal_id == SYSTEM_PRINCIPAL_ID,
                    )
                )
                == 0
            )
            receipt = db.get_one(CommandReceipt, first.receipt.id)
            assert (receipt.workspace_id, receipt.principal_id, receipt.operation) == (
                workspace,
                SYSTEM_PRINCIPAL_ID,
                "experiment.responses.system_refresh",
            )
            batch = db.get_one(ResponseJobBatch, receipt.result_id)
            assert (batch.admission_kind, batch.job_count) == ("system", 1)
            job = db.get_one(Job, claim.job_id)
            assert (job.workspace_id, job.principal_id, job.receipt_id, job.state) == (
                workspace,
                SYSTEM_PRINCIPAL_ID,
                receipt.id,
                "succeeded",
            )
            audit = db.scalars(
                select(AuditLog).filter_by(
                    receipt_id=receipt.id,
                    action="create",
                    target_type="response_job",
                    target_id=str(batch.id),
                )
            ).one()
            assert isinstance(audit.after_json, dict)
            assert (audit.workspace_id, audit.principal_id, audit.after_json["cause"]) == (
                workspace,
                SYSTEM_PRINCIPAL_ID,
                cause,
            )
            published = db.scalars(select(ExperimentResponseResult).filter_by(job_id=job.id)).one()
            assert published.plan_registration_id == registration


@pytest.mark.parametrize("replay", [False, True])
def test_workspace_runner_refuses_and_audits_other_operations(retained_study, http_request, replay):
    actor = system_principal(DEVELOPMENT_SANDBOX_ID)
    command = CommandRequest(
        "run.update", "refused-run-update", {"run_id": str(retained_study.run_id)}, {}
    )
    with Session(retained_study.engine) as db:
        db.execute(
            update(Run).where(Run.id == retained_study.run_id).values(name="Uncommitted rename")
        )
        if replay:
            attempt = partial(
                replay_command,
                db,
                actor=actor,
                minimum_role="scientist",
                capability=None,
                request=command,
            )
        else:
            attempt = partial(
                run_scoped_command,
                http_request(method="PATCH"),
                db,
                actor,
                command,
                handler=lambda _: pytest.fail("Refused command reached the handler"),
                check_visibility=lambda: pytest.fail("Refused command checked visibility"),
                minimum_role="scientist",
                capability=None,
            )
        with pytest.raises(HTTPException) as refused:
            attempt()
    assert (refused.value.status_code, refused.value.detail) == (
        403,
        {"code": "system_scope_refused"},
    )
    with Session(retained_study.engine) as db:
        assert db.get_one(Run, retained_study.run_id).name == "Retained run"
        assert db.scalars(select(CommandReceipt).filter_by(principal_id=actor.id)).first() is None
        audit = db.scalars(select(AuditLog).filter_by(principal_id=actor.id, action="refuse")).one()
        assert (audit.workspace_id, audit.receipt_id, audit.target_type) == (
            DEVELOPMENT_SANDBOX_ID,
            None,
            "system_command",
        )
        assert audit.after_json["operation"] == "run.update"
        assert audit.after_json["code"] == "system_scope_refused"


def test_database_confines_system_memberships_receipts_jobs_and_batches(retained_study):
    study = retained_study
    with Session(study.engine) as db:
        receipt = db.get_one(CommandReceipt, study.receipt_id)
        original = db.get_one(ResponseJobBatch, receipt.result_id)
        membership = insert(WorkspaceMembership).values(
            workspace_id=receipt.workspace_id,
            service_principal_id=SYSTEM_PRINCIPAL_ID,
            role_id=db.scalar(select(Role.id).where(Role.name == "scientist")),
        )
        platform_role = insert(ServicePrincipalRole).values(
            service_principal_id=SYSTEM_PRINCIPAL_ID,
            role_id=db.scalar(select(Role.id).where(Role.name == "admin")),
        )
        wrong_receipt = insert(CommandReceipt).values(
            workspace_id=receipt.workspace_id,
            principal_type="service",
            principal_id=SYSTEM_PRINCIPAL_ID,
            operation="run.update",
            idempotency_key="bad",
            request_hash="0" * 64,
            status_code=200,
            result_kind="run",
        )
        wrong_job = insert(Job).values(
            id=uuid4(),
            workspace_id=receipt.workspace_id,
            kind="preview",
            max_attempts=1,
            receipt_id=receipt.id,
            principal_type="service",
            principal_id=SYSTEM_PRINCIPAL_ID,
            actor_name="system",
            credential_kind="system",
        )
        batch = insert(ResponseJobBatch).values(
            workspace_id=receipt.workspace_id,
            experiment_id=original.experiment_id,
            receipt_id=receipt.id,
            run_ids=original.run_ids,
            spec_version_ids=original.spec_version_ids,
            expected_record_revision=original.expected_record_revision,
            expected_context_revision=original.expected_context_revision,
            job_count=0,
            actor_name="system",
        )
        for statement, constraint in (
            (membership, "chk_workspace_memberships_no_system"),
            (platform_role, "chk_service_principal_roles_no_system"),
            (wrong_receipt, "chk_command_receipts_system_scope"),
            (wrong_job, "chk_jobs_authority"),
            (
                batch.values(admission_kind="refresh", principal_id=SYSTEM_PRINCIPAL_ID),
                "chk_response_job_batches_system_principal",
            ),
            (
                batch.values(admission_kind="system", principal_id=study.principal_id),
                "chk_response_job_batches_system_principal",
            ),
        ):
            with pytest.raises(IntegrityError) as refused, db.begin_nested():
                db.execute(statement)
            assert isinstance(refused.value.orig, CheckViolation)
            assert refused.value.orig.diag.constraint_name == constraint


def test_api_key_resolution_excludes_the_system_identity(responses):
    _, engine, _, _ = responses
    with Session(engine) as db:
        for empty_hash in ("", None):
            with pytest.raises(HTTPException) as refused:
                _resolve_service_principal(db, empty_hash)
            assert refused.value.status_code == 401
        key_hash = "a" * 64
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(
                update(ServicePrincipal)
                .where(ServicePrincipal.id == SYSTEM_PRINCIPAL_ID)
                .values(
                    api_key_hash=key_hash,
                )
            )
        integration = ServicePrincipal(name="Bench integration", api_key_hash=key_hash)
        db.add(integration)
        db.flush()
        resolved = _resolve_service_principal(db, key_hash)
        assert resolved.id == integration.id and resolved.display_name == "Bench integration"


def test_platform_runner_refuses_the_system_identity(responses):
    _, engine, _, _ = responses
    with Session(engine) as db, pytest.raises(HTTPException) as refused:
        execute_platform_command(
            db,
            actor=system_principal(DEVELOPMENT_SANDBOX_ID),
            operation="unit.update",
            handler=lambda _: pytest.fail("System reached the platform handler"),
            serializer=lambda: pytest.fail("System reached the platform serializer"),
        )
    assert (refused.value.status_code, refused.value.detail) == (
        403,
        {"code": "system_scope_refused"},
    )
    with Session(engine) as db:
        audit = db.scalars(
            select(AuditLog).filter_by(
                principal_id=SYSTEM_PRINCIPAL_ID,
                action="refuse",
                target_type="system_command",
            )
        ).one()
        assert audit.after_json["operation"] == "unit.update"


def test_workspace_authority_and_role_checks_refuse_system_principal(responses):
    _, engine, _, _ = responses
    actor = system_principal(DEVELOPMENT_SANDBOX_ID)
    with Session(engine) as db:
        for check in (
            partial(assert_live_workspace_authority, db, actor, "viewer"),
            partial(require_workspace_role("viewer"), actor),
        ):
            with pytest.raises(HTTPException) as refused:
                check()
            assert (refused.value.status_code, refused.value.detail) == (
                403,
                {"code": "system_scope_refused"},
            )


@pytest.mark.parametrize("busy_writes", [1, 2])
def test_refusal_survives_a_busy_audit_write(responses, monkeypatch, caplog, busy_writes):
    _, engine, _, _ = responses
    stage = system_command_audit.stage_required_audit
    remaining = busy_writes

    def stage_after_contention(*args, **kwargs):
        nonlocal remaining
        if remaining:
            remaining -= 1
            raise CommandBusyError()
        return stage(*args, **kwargs)

    monkeypatch.setattr(system_command_audit, "stage_required_audit", stage_after_contention)
    with Session(engine) as db, pytest.raises(HTTPException) as refused:
        execute_platform_command(
            db,
            actor=system_principal(DEVELOPMENT_SANDBOX_ID),
            operation="unit.update",
            handler=lambda _: pytest.fail("System reached the platform handler"),
        )
    assert (refused.value.status_code, refused.value.detail) == (
        403,
        {"code": "system_scope_refused"},
    )
    with Session(engine) as db:
        rows = db.scalars(
            select(AuditLog).filter_by(
                principal_id=SYSTEM_PRINCIPAL_ID,
                action="refuse",
            )
        ).all()
        if busy_writes == 1:
            assert [row.after_json["operation"] for row in rows] == ["unit.update"]
        else:
            assert rows == []
            assert refused.value.__cause__ is None
            assert refused.value.__context__ is None
            assert (
                "Refusal audit failed for unit.update (CommandBusyError)."
                in refused.value.__notes__
            )
            assert "Failed to audit refused system command unit.update" in caplog.text
