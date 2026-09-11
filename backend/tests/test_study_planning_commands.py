"""Publication, receipt and live-authority contracts exercised against PostgreSQL."""

from datetime import datetime, timedelta, timezone
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import DBAPIError

from app.services.curation_errors import CurationValidationError
from app.services.upload_destination import UploadDestinationError

from app.core.auth import require_auth
from app.core.authorization import get_authorization_context
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
    membership_id,
    WORKSPACE_ADMIN_USER_ID,
)
from app.main import app
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    Experiment,
    ExperimentChange,
    Role,
    User,
    UserSession,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal, WorkspaceAccess

pytestmark = pytest.mark.integration


@pytest.fixture
def planning(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "150")
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "1000")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        db.commit()
    actor = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    app.dependency_overrides[require_auth] = lambda: actor
    try:
        with TestClient(app) as client:
            yield client, engine, actor
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _create(client, *, key="planning-create-01", **fields):
    return client.post(
        "/api/experiments",
        headers={"Idempotency-Key": key},
        json={
            "name": "pH screen",
            "experiment_type": "optimization",
            **fields,
        },
    )


def _counts(engine):
    with Session(engine) as db:
        return tuple(
            db.query(model).count()
            for model in (Experiment, ExperimentChange, CommandReceipt, AuditLog)
        )


def test_create_replay_edit_noop_and_activity_commit_as_one(planning):
    client, engine, _ = planning
    first = _create(client, objective=" Rank titer ")
    assert first.status_code == 201, first.text
    receipt = first.json()
    assert set(receipt) == {
        "receipt_id",
        "operation",
        "idempotency_key",
        "status_code",
        "committed_at",
        "result",
    }
    experiment_id = receipt["result"]["id"]
    assert receipt["result"]["record_revision"] == "1"
    assert receipt["result"]["context_revision"] == "1"
    assert _counts(engine) == (1, 1, 1, 1)
    replay = _create(client, objective="Rank titer")
    assert replay.status_code == 201
    assert replay.json() == receipt
    assert replay.headers["Command-Replayed"] == "true"
    mismatch = _create(client, objective="Different")
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "idempotency_key_mismatch"
    detail = client.get(f"/api/experiments/{experiment_id}")
    assert detail.json()["status"] == "planned"
    assert detail.json()["objective"] == "Rank titer"
    assert detail.headers["Cache-Control"] == "private, no-store"
    headers = {"Idempotency-Key": "planning-update-01", "If-Match": detail.headers["ETag"]}
    changed = client.patch(
        f"/api/experiments/{experiment_id}", headers=headers, json={"name": "pH screen B"}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["result"]["record_revision"] == "2"
    assert changed.json()["result"]["context_revision"] == "1"
    assert (
        client.patch(
            f"/api/experiments/{experiment_id}", headers=headers, json={"name": "pH screen B"}
        ).json()
        == changed.json()
    )
    noop = client.patch(
        f"/api/experiments/{experiment_id}",
        headers={"Idempotency-Key": "planning-noop-01", "If-Match": changed.headers["ETag"]},
        json={"name": "pH screen B"},
    )
    assert noop.status_code == 200
    assert noop.json()["result"]["record_revision"] == "2"
    assert _counts(engine) == (1, 2, 3, 2)
    activity = client.get(f"/api/experiments/{experiment_id}/activity?limit=1")
    assert activity.status_code == 200
    assert activity.json()["total"] == 2
    change = activity.json()["changes"][0]
    assert change["changed_fields"] == ["name"]
    assert change["before"] == {"name": "pH screen"}
    assert change["after"] == {"name": "pH screen B"}
    with Session(engine) as db:
        assert all(row.audit_log_id is not None for row in db.query(ExperimentChange))


@pytest.mark.parametrize("header, status", [(None, 428), ("*", 412), ('"experiment:bad:0"', 412)])
def test_edit_preconditions_fail_without_receipt(planning, header, status):
    client, engine, _ = planning
    first = _create(client)
    experiment_id = first.json()["result"]["id"]
    headers = {"Idempotency-Key": "planning-update-01"}
    if header is not None:
        headers["If-Match"] = header
    response = client.patch(
        f"/api/experiments/{experiment_id}", headers=headers, json={"name": "new"}
    )
    assert response.status_code == status
    assert _counts(engine) == (1, 1, 1, 1)


@pytest.mark.parametrize("field", ["owner_membership_id", "predecessor_id"])
@pytest.mark.parametrize("foreign", [False, True])
def test_hidden_references_are_generic_404_even_for_viewer(planning, field, foreign):
    client, engine, actor = planning
    identifier = uuid4()
    with Session(engine) as db:
        if foreign and field == "owner_membership_id":
            identifier = membership_id(COMPANY_SCIENTIST_USER_ID, COMPANY_HISTORY_ID)
        elif foreign:
            experiment = Experiment(id=identifier, workspace_id=COMPANY_HISTORY_ID, name="Hidden")
            db.add(experiment)
        membership = db.get(
            WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        )
        membership.role_id = db.query(Role.id).filter(Role.name == "viewer").scalar()
        db.commit()
    actor.active_workspace.role = "viewer"
    response = _create(client, **{field: str(identifier)})
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
    with Session(engine) as db:
        assert db.query(CommandReceipt).count() == 0


def test_visible_insufficient_permission_is_403(planning):
    client, engine, actor = planning
    actor.active_workspace.role = "viewer"
    app.dependency_overrides[get_authorization_context] = lambda: actor
    response = _create(client)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "workspace_permission_denied"
    assert _counts(engine) == (0, 0, 0, 0)


def test_inactive_owner_is_retained_but_cannot_be_assigned(planning):
    client, engine, _ = planning
    owner_id = membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
    first = _create(client, owner_membership_id=str(owner_id))
    assert first.status_code == 201, first.text
    with Session(engine) as db:
        owner = db.get(WorkspaceMembership, owner_id)
        owner.is_active = False
        db.commit()
    # Another live reader is needed after revoking the authoring membership.
    from app.db.seeds.workspaces import WORKSPACE_ADMIN_USER_ID

    actor = Principal(
        id=WORKSPACE_ADMIN_USER_ID, display_name="Admin", principal_type="user", roles=["admin"]
    )
    app.dependency_overrides[require_auth] = lambda: actor
    headers = {"X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID)}
    detail = client.get(f"/api/experiments/{first.json()['result']['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["owner"]["is_active"] is False
    response = client.post(
        "/api/experiments",
        headers={**headers, "Idempotency-Key": "inactive-owner-01"},
        json={"name": "New", "experiment_type": "other", "owner_membership_id": str(owner_id)},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "owner_membership_unavailable"


@pytest.mark.parametrize(
    "revocation",
    ["workspace", "user", "membership", "role", "session", "expired", "missing_session"],
)
def test_live_authority_rejects_stale_dependency_on_replay(planning, revocation):
    client, engine, actor = planning
    session_id = uuid4()
    with Session(engine) as db:
        db.add(UserSession(id=session_id, user_id=actor.id, current_token_id=uuid4().hex))
        db.commit()
    actor.credential_type = "session"
    actor.session_id = session_id
    actor.credential_expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    first = _create(client)
    assert first.status_code == 201, first.text
    app.dependency_overrides[get_authorization_context] = lambda: actor
    with Session(engine) as db:
        if revocation == "workspace":
            db.get(Workspace, DEVELOPMENT_SANDBOX_ID).status = "archived"
        elif revocation == "user":
            db.get(User, actor.id).is_active = False
        elif revocation == "membership":
            db.get(
                WorkspaceMembership, membership_id(actor.id, DEVELOPMENT_SANDBOX_ID)
            ).is_active = False
        elif revocation == "role":
            db.get(WorkspaceMembership, membership_id(actor.id, DEVELOPMENT_SANDBOX_ID)).role_id = (
                db.query(Role.id).filter(Role.name == "viewer").scalar()
            )
        elif revocation == "session":
            db.get(UserSession, session_id).revoked_at = datetime.now(timezone.utc)
        elif revocation == "expired":
            actor.credential_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        else:
            actor.session_id = None
        db.commit()
    response = _create(client)
    expected = (
        404 if revocation in {"workspace", "membership"} else 403 if revocation == "role" else 401
    )
    assert response.status_code == expected, response.text
    assert _counts(engine) == (1, 1, 1, 1)


def test_audit_failure_rolls_back_even_in_non_strict_environment(
    planning, guarded_database, monkeypatch
):
    client, engine, _ = planning
    monkeypatch.setenv("AUDIT_STRICT", "false")
    owner = create_engine(guarded_database.migration_database_url)
    with owner.begin() as connection:
        connection.execute(
            text("""
            CREATE FUNCTION reject_planning_audit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'forced audit failure'; END $$;
            CREATE TRIGGER reject_planning_audit BEFORE INSERT ON audit_logs
            FOR EACH ROW EXECUTE FUNCTION reject_planning_audit();
        """)
        )
    try:
        with pytest.raises(DBAPIError, match="forced audit failure"):
            _create(client)
        assert _counts(engine) == (0, 0, 0, 0)
    finally:
        with owner.begin() as connection:
            connection.execute(
                text(
                    "DROP TRIGGER reject_planning_audit ON audit_logs; DROP FUNCTION reject_planning_audit()"
                )
            )
        owner.dispose()
    retry = _create(client)
    assert retry.status_code == 201, retry.text


def test_ingestion_audit_lock_returns_bounded_busy_and_same_key_retry(planning, guarded_database):
    client, engine, _ = planning
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with owner.connect() as blocker:
            blocker.execute(text("SELECT id FROM audit_chain_head WHERE id = 1 FOR UPDATE"))
            started = monotonic()
            busy = _create(client)
            assert busy.status_code == 409, busy.text
            assert busy.json()["detail"]["code"] == "command_busy"
            assert busy.headers["Retry-After"] == "1"
            assert monotonic() - started < 2.0
            assert _counts(engine) == (0, 0, 0, 0)
            blocker.rollback()
        retry = _create(client)
        assert retry.status_code == 201, retry.text
        assert _counts(engine) == (1, 1, 1, 1)
    finally:
        owner.dispose()


def test_predecessors_reject_cycles_and_self(planning):
    client, _, _ = planning
    first = _create(client)
    first_id = first.json()["result"]["id"]
    second = _create(client, key="planning-create-02", predecessor_id=first_id)
    assert second.status_code == 201, second.text
    first_path = f"/api/experiments/{first_id}"
    for key, predecessor, expected in (
        ("self", first_id, 422),
        ("cycle", second.json()["result"]["id"], 409),
    ):
        response = client.patch(
            first_path,
            headers={"Idempotency-Key": f"planning-{key}-01", "If-Match": first.headers["ETag"]},
            json={"predecessor_id": predecessor},
        )
        assert response.status_code == expected, response.text


def test_command_budget_spans_statements_and_rolls_back_all_publication(planning, monkeypatch):
    from app.schemas.experiments import ExperimentCreate
    from app.services.audit_context import AuditContext
    from app.services.command_receipts import CommandBusyError, CommandRequest, execute_command
    from app.services.experiments import create_experiment

    client, engine, actor = planning
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "300")
    command = CommandRequest(
        operation="experiment.create",
        idempotency_key="planning-create-01",
        path={},
        body=ExperimentCreate(name="pH screen", experiment_type="optimization").model_dump(
            mode="json"
        ),
    )
    with Session(engine) as db:

        def slow_handler(context):
            result = create_experiment(db, context)
            db.execute(text("SELECT pg_sleep(0.2)"))
            db.execute(text("SELECT pg_sleep(0.2)"))
            return result

        started = monotonic()
        with pytest.raises(CommandBusyError):
            execute_command(
                db,
                capability="planning",
                actor=actor,
                audit=AuditContext.test(actor),
                minimum_role="scientist",
                request=command,
                check_visibility=lambda: None,
                handler=slow_handler,
            )
        assert monotonic() - started < 1.0
        assert db.execute(text("SHOW statement_timeout")).scalar_one() == "0"
        db.rollback()
    assert _counts(engine) == (0, 0, 0, 0)
    retry = _create(client)
    assert retry.status_code == 201, retry.text


def test_command_budget_expiry_at_commit_rolls_back_staged_receipt(planning, monkeypatch):
    client, engine, _ = planning
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "150")

    def delay_publication(session):
        if not session.in_nested_transaction():
            sleep(0.2)

    event.listen(Session, "before_commit", delay_publication)
    try:
        refused = _create(client)
    finally:
        event.remove(Session, "before_commit", delay_publication)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "command_busy"
    assert _counts(engine) == (0, 0, 0, 0)
    retry = _create(client)
    assert retry.status_code == 201, retry.text


@pytest.mark.parametrize(
    "status, legacy, code",
    [
        ("legacy", "prototype", "experiment_legacy_unclassified"),
        ("completed", None, "experiment_not_editable"),
        ("archived", None, "experiment_not_editable"),
    ],
)
def test_noneditable_studies_reject_metadata_mutation(planning, status, legacy, code):
    client, engine, _ = planning
    experiment_id = uuid4()
    with Session(engine) as db:
        db.add(
            Experiment(
                id=experiment_id,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Historical",
                status=status,
                legacy_status=legacy,
            )
        )
        db.commit()
    detail = client.get(f"/api/experiments/{experiment_id}")
    assert detail.status_code == 200
    response = client.patch(
        f"/api/experiments/{experiment_id}",
        headers={"Idempotency-Key": "planning-update-01", "If-Match": detail.headers["ETag"]},
        json={"name": "Changed"},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == code
    assert _counts(engine) == (1, 0, 0, 0)


def test_service_key_rotation_revokes_command_replay(planning):
    from app.models.domain import ServicePrincipal

    client, engine, _ = planning
    service_id = uuid4()
    with Session(engine) as db:
        db.add(ServicePrincipal(id=service_id, name="Service", api_key_hash="a" * 64))
        db.flush()
        db.add(
            WorkspaceMembership(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                service_principal_id=service_id,
                role_id=db.query(Role.id).filter(Role.name == "scientist").scalar(),
            )
        )
        db.commit()
    actor = Principal(
        id=service_id,
        display_name="Service",
        principal_type="service",
        roles=["scientist"],
        credential_type="api_key",
        api_key_hash="a" * 64,
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="sandbox", name="Sandbox", role="scientist"
        ),
    )
    app.dependency_overrides[require_auth] = lambda: actor
    first = _create(client)
    assert first.status_code == 201, first.text
    with Session(engine) as db:
        db.get(ServicePrincipal, service_id).api_key_hash = "b" * 64
        db.commit()
    app.dependency_overrides[get_authorization_context] = lambda: actor
    replay = _create(client)
    assert replay.status_code == 401
    assert _counts(engine) == (1, 1, 1, 1)


@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE command_receipts SET result_record_revision = 100 WHERE id = :id",
        "DELETE FROM command_receipts WHERE id = :id",
        "DELETE FROM experiment_changes WHERE receipt_id = :id",
    ],
)
def test_committed_receipt_and_history_are_retained(planning, mutation):
    client, engine, _ = planning
    first = _create(client)
    assert first.status_code == 201, first.text
    with engine.connect() as connection:
        with pytest.raises(DBAPIError) as caught:
            with connection.begin():
                connection.execute(text(mutation), {"id": first.json()["receipt_id"]})
        assert caught.value.orig.sqlstate == "23514"
    assert _create(client).json() == first.json()


def test_history_cannot_reference_another_experiment_receipt(planning):
    client, engine, _ = planning
    first = _create(client)
    second = _create(client, key="planning-create-02")
    assert first.status_code == second.status_code == 201
    with engine.connect() as connection:
        with pytest.raises(DBAPIError) as caught:
            with connection.begin():
                connection.execute(
                    text("""
                    INSERT INTO experiment_changes
                    (workspace_id, experiment_id, operation, actor_name, receipt_id,
                     after_snapshot, record_revision, context_revision, digest)
                    VALUES (:workspace,:experiment,'experiment.update','Actor',:receipt,'{}',2,1,:digest)
                    """),
                    {
                        "workspace": DEVELOPMENT_SANDBOX_ID,
                        "experiment": first.json()["result"]["id"],
                        "receipt": second.json()["receipt_id"],
                        "digest": "0" * 64,
                    },
                )
        assert caught.value.orig.sqlstate == "23503"
    assert _counts(engine) == (2, 2, 2, 2)


@pytest.mark.parametrize(
    "revocation",
    [
        "UPDATE workspaces SET status = 'archived' WHERE id = :workspace",
        "UPDATE users SET is_active = false WHERE id = :actor",
        "UPDATE workspace_memberships SET is_active = false WHERE id = :membership",
        "UPDATE user_sessions SET revoked_at = clock_timestamp() WHERE id = :session",
    ],
)
def test_live_authority_locks_prevent_revocation_during_publication(planning, revocation):
    from app.schemas.experiments import ExperimentCreate
    from app.services.audit_context import AuditContext
    from app.services.command_receipts import CommandRequest, execute_command
    from app.services.experiments import create_experiment

    _, engine, actor = planning
    session_id = uuid4()
    with Session(engine) as db:
        db.add(UserSession(id=session_id, user_id=actor.id, current_token_id=uuid4().hex))
        db.commit()
    actor.credential_type = "session"
    actor.session_id = session_id
    actor.credential_expires_at = datetime.now(timezone.utc) + timedelta(minutes=1)
    command = CommandRequest(
        operation="experiment.create",
        idempotency_key="authority-lock-01",
        path={},
        body=ExperimentCreate(name="Study", experiment_type="other").model_dump(mode="json"),
    )
    with Session(engine) as db, engine.connect() as revoker:
        revoker.execute(text("SET lock_timeout = 100"))
        revoker.commit()

        def handler(context):
            with pytest.raises(DBAPIError) as caught:
                revoker.execute(
                    text(revocation),
                    {
                        "workspace": DEVELOPMENT_SANDBOX_ID,
                        "actor": actor.id,
                        "membership": membership_id(actor.id, DEVELOPMENT_SANDBOX_ID),
                        "session": session_id,
                    },
                )
            assert caught.value.orig.sqlstate == "55P03"
            revoker.rollback()
            return create_experiment(db, context)

        outcome = execute_command(
            db,
            capability="planning",
            actor=actor,
            audit=AuditContext.test(actor),
            minimum_role="scientist",
            request=command,
            check_visibility=lambda: None,
            handler=handler,
        )
        assert outcome.receipt.status_code == 201
    assert _counts(engine) == (1, 1, 1, 1)


def test_access_expiring_during_command_cannot_publish(planning):
    from fastapi import HTTPException
    from app.schemas.experiments import ExperimentCreate
    from app.services.audit_context import AuditContext
    from app.services.command_receipts import CommandRequest, execute_command
    from app.services.experiments import create_experiment

    _, engine, actor = planning
    session_id = uuid4()
    with Session(engine) as db:
        db.add(UserSession(id=session_id, user_id=actor.id, current_token_id=uuid4().hex))
        db.commit()
    actor.credential_type = "session"
    actor.session_id = session_id
    actor.credential_expires_at = datetime.now(timezone.utc) + timedelta(milliseconds=150)
    command = CommandRequest(
        operation="experiment.create",
        idempotency_key="expiry-during-01",
        path={},
        body=ExperimentCreate(name="Study", experiment_type="other").model_dump(mode="json"),
    )
    with Session(engine) as db:

        def handler(context):
            result = create_experiment(db, context)
            db.execute(text("SELECT pg_sleep(0.2)"))
            return result

        with pytest.raises(HTTPException) as caught:
            execute_command(
                db,
                capability="planning",
                actor=actor,
                audit=AuditContext.test(actor),
                minimum_role="scientist",
                request=command,
                check_visibility=lambda: None,
                handler=handler,
            )
        assert caught.value.status_code == 401
    assert _counts(engine) == (0, 0, 0, 0)


def test_guarded_workspace_reset_removes_planning_children_and_keeps_audit(planning, tmp_path):
    from app.models.domain import CommandReceiptExperiment, ExperimentDesignUnit, ExperimentUnitBinding, Run
    from sqlalchemy.exc import IntegrityError
    from scripts.synth_data.demo_reset import reset_workspace

    client, engine, _ = planning
    first = _create(client)
    assert first.status_code == 201, first.text
    experiment_id = first.json()["result"]["id"]
    other_id = _create(client, key="reset-other-study").json()["result"]["id"]
    group_id = uuid4()
    with Session(engine) as db:
        run = Run(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            experiment_id=experiment_id,
            name="Execution",
        )
        db.add(run)
        db.flush()
        unit = ExperimentDesignUnit(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            experiment_id=experiment_id,
            current_run_id=run.id,
            position=1,
        )
        db.add(unit)
        db.flush()
        db.add(
            ExperimentUnitBinding(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                experiment_id=experiment_id,
                unit_id=unit.id,
                run_id=run.id,
            )
        )
        parents = db.query(Experiment).filter(Experiment.id.in_([experiment_id, other_id])).order_by(Experiment.id).all()
        db.add(CommandReceipt(
            id=group_id, workspace_id=DEVELOPMENT_SANDBOX_ID, principal_id=DEVELOPER_USER_ID,
            principal_type="user", operation="experiment.runs.move", idempotency_key="reset-multi-parent",
            request_hash="0" * 64, status_code=200, result_kind="experiment_move", result_id=group_id,
            result_experiment_ids=[parent.id for parent in parents],
        ))
        db.add_all(CommandReceiptExperiment(
            receipt_id=group_id, workspace_id=DEVELOPMENT_SANDBOX_ID, experiment_id=parent.id,
            record_revision=parent.record_revision, context_revision=parent.context_revision,
        ) for parent in parents)
        db.commit()
        with pytest.raises(IntegrityError):
            db.execute(text("UPDATE command_receipt_experiments SET record_revision=record_revision+1 WHERE receipt_id=:id"), {"id": group_id})
        db.rollback()
        db.execute(text("DELETE FROM experiments WHERE id=:id"), {"id": experiment_id})
        db.commit()
        retained = db.get(CommandReceipt, group_id)
        assert len(retained.result_experiment_ids) == 2
        assert db.query(CommandReceiptExperiment).filter(CommandReceiptExperiment.receipt_id == group_id).count() == 1
        with pytest.raises(IntegrityError):
            db.execute(text("DELETE FROM experiments WHERE id=:id"), {"id": other_id})
            db.commit()
        db.rollback()
        workspace = db.get(Workspace, DEVELOPMENT_SANDBOX_ID)
        reset_workspace(
            db, workspace=workspace, confirmation=f"RESET {workspace.slug}", storage_root=tmp_path
        )
        assert db.query(Run).count() == 0
        assert db.query(ExperimentDesignUnit).count() == 0
        assert db.query(ExperimentUnitBinding).count() == 0
        assert db.query(CommandReceiptExperiment).count() == 0
    assert _counts(engine) == (0, 0, 0, 2)


def test_owner_discovery_is_bounded_workspace_local_and_active_human_only(planning):
    from app.models.domain import ServicePrincipal

    client, engine, _ = planning
    with Session(engine) as db:
        role_id = db.query(Role.id).filter(Role.name == "scientist").scalar()
        for user_active, membership_active in ((False, True), (True, False)):
            user_id = uuid4()
            db.add(
                User(
                    id=user_id,
                    display_name="Unavailable",
                    email=f"{user_id}@example.test",
                    is_active=user_active,
                )
            )
            db.flush()
            db.add(
                WorkspaceMembership(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    user_id=user_id,
                    role_id=role_id,
                    is_active=membership_active,
                )
            )
        service_id = uuid4()
        db.add(ServicePrincipal(id=service_id, name="Automaton", api_key_hash="c" * 64))
        db.flush()
        db.add(
            WorkspaceMembership(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                service_principal_id=service_id,
                role_id=role_id,
            )
        )
        db.get(User, DEVELOPER_USER_ID).display_name = "Devel%oper"
        db.commit()
    response = client.get("/api/experiments/owners")
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 2
    options = response.json()["owners"]
    assert {row["membership_id"] for row in options} == {
        str(membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)),
        str(membership_id(WORKSPACE_ADMIN_USER_ID, DEVELOPMENT_SANDBOX_ID)),
    }
    assert all(row["is_active"] is True and row["email"] for row in options)
    assert response.headers["Cache-Control"] == "private, no-store"
    page = client.get("/api/experiments/owners?limit=1&offset=1")
    assert page.json()["total"] == 2
    assert len(page.json()["owners"]) == 1
    literal = client.get("/api/experiments/owners", params={"search": " % "})
    assert [row["display_name"] for row in literal.json()["owners"]] == ["Devel%oper"]


def test_program_discovery_deduplicates_and_excludes_other_workspaces(planning):
    client, engine, _ = planning
    with Session(engine) as db:
        db.add_all(
            [
                Experiment(
                    workspace_id=DEVELOPMENT_SANDBOX_ID, name=f"Study {index}", program=program
                )
                for index, program in enumerate(("A", "A", "B_2", None))
            ]
        )
        db.add(Experiment(workspace_id=COMPANY_HISTORY_ID, name="Hidden", program="Secret"))
        db.commit()
    response = client.get("/api/experiments/facets?limit=1&offset=1")
    assert response.status_code == 200, response.text
    assert response.json() == {"programs": ["B_2"], "total": 2, "limit": 1, "offset": 1}
    assert response.headers["Cache-Control"] == "private, no-store"
    literal = client.get("/api/experiments/facets", params={"search": " _ "})
    assert literal.json()["programs"] == ["B_2"]


@pytest.mark.parametrize("path", ["owners", "facets"])
@pytest.mark.parametrize("params", [{"limit": 201}, {"offset": -1}, {"search": "   "}])
def test_discovery_rejects_invalid_search_and_page_boundaries(planning, path, params):
    client, _, _ = planning
    assert client.get(f"/api/experiments/{path}", params=params).status_code == 422


def _design_edit(client, experiment_id, path, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.put(
        f"/api/experiments/{experiment_id}/{path}",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
        json=body,
    )


def _design_seed(client):
    experiment_id = _create(client).json()["result"]["id"]
    factor = _design_edit(
        client,
        experiment_id,
        "factors",
        {
            "factors": [
                {"name": "pH", "kind": "numeric", "dimensionless": True, "position": 1},
                {"name": "Feed", "kind": "categorical", "levels": ["A", "B"], "position": 2},
            ]
        },
    )
    assert factor.status_code == 200, factor.text
    units = _design_edit(
        client,
        experiment_id,
        "design-units",
        {
            "units": [
                {"label": "Control", "sample_role": "control", "position": 1, "placement": "A1"},
                {
                    "label": "Treatment",
                    "sample_role": "treatment",
                    "position": 2,
                    "placement": "A2",
                },
            ]
        },
    )
    assert units.status_code == 200, units.text
    factor_read = client.get(f"/api/experiments/{experiment_id}/factors")
    unit_read = client.get(f"/api/experiments/{experiment_id}/design-units")
    assert factor_read.status_code == unit_read.status_code == 200
    return experiment_id, factor_read.json()["factors"], unit_read.json()["units"]


def test_design_versions_pin_conditions_and_keep_recorded_history(planning):
    from app.models.domain import ConditionAssignment, FactorDefinitionVersion

    client, engine, _ = planning
    experiment_id, factors, units = _design_seed(client)
    numeric, category = factors
    cell = {"unit_id": units[0]["id"], "factor_id": numeric["id"]}
    first = _design_edit(
        client,
        experiment_id,
        "conditions",
        {
            "assignments": [
                {**cell, "kind": "planned", "value_numeric": "7.20"},
                {**cell, "kind": "recorded", "value_numeric": "7.1", "provenance": "batch record"},
            ]
        },
    )
    assert first.status_code == 200, first.text
    assert first.json()["result"]["context_revision"] == "4"
    edited = _design_edit(
        client,
        experiment_id,
        "factors",
        {
            "factors": [
                {"id": numeric["id"], "name": "Initial pH"},
                {"id": category["id"], "levels": ["A", "C"]},
            ]
        },
    )
    assert edited.status_code == 200, edited.text
    retained = client.get(f"/api/experiments/{experiment_id}/conditions").json()["assignments"]
    assert {row["factor_version"]["name"] for row in retained} == {"pH"}
    assert {row["factor_version"]["id"] for row in retained} == {numeric["active_version"]["id"]}
    correction = {
        "assignments": [
            {
                **cell,
                "kind": "recorded",
                "value_numeric": "7.3",
                "provenance": "batch record",
                "reason": "transcription correction",
            }
        ]
    }
    corrected = _design_edit(client, experiment_id, "conditions", correction)
    assert corrected.status_code == 200, corrected.text
    current = client.get(f"/api/experiments/{experiment_id}/conditions?kind=recorded").json()
    assert current["total"] == 1
    assert current["assignments"][0]["value_numeric"] == "7.3"
    assert current["assignments"][0]["factor_version"]["name"] == "Initial pH"
    with Session(engine) as db:
        assert db.query(ConditionAssignment).count() == 3
        assert (
            db.query(ConditionAssignment)
            .filter(ConditionAssignment.superseded_at.is_not(None))
            .count()
            == 1
        )
        assert db.query(FactorDefinitionVersion).count() == 4
    cleared = _design_edit(
        client,
        experiment_id,
        "conditions",
        {"assignments": [{**cell, "kind": "recorded", "clear": True, "reason": "invalid source"}]},
    )
    assert cleared.status_code == 200, cleared.text
    assert (
        client.get(f"/api/experiments/{experiment_id}/conditions?kind=recorded").json()["total"]
        == 0
    )


def test_design_batch_replay_noop_swaps_and_atomic_rejections(planning):
    client, engine, _ = planning
    experiment_id, factors, units = _design_seed(client)
    before = _counts(engine)
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    invalid = _design_edit(
        client,
        experiment_id,
        "design-units",
        {
            "units": [
                {"id": units[0]["id"], "label": "Changed"},
                {"id": units[1]["id"], "placement": "A1"},
            ]
        },
    )
    assert invalid.status_code == 422, invalid.text
    assert _counts(engine) == before
    body = {
        "units": [
            {"id": units[0]["id"], "placement": "A2"},
            {"id": units[1]["id"], "placement": "A1"},
        ]
    }
    swapped = _design_edit(
        client, experiment_id, "design-units", body, key="design-swap-units", etag=etag
    )
    assert swapped.status_code == 200, swapped.text
    replay = _design_edit(
        client, experiment_id, "design-units", body, key="design-swap-units", etag=etag
    )
    assert replay.json() == swapped.json()
    assert replay.headers["Command-Replayed"] == "true"
    noop = _design_edit(client, experiment_id, "design-units", body)
    assert noop.json()["result"] == swapped.json()["result"]
    factors_swapped = _design_edit(
        client,
        experiment_id,
        "factors",
        {
            "factors": [
                {"id": factors[0]["id"], "name": "Feed"},
                {"id": factors[1]["id"], "name": "pH"},
            ]
        },
    )
    assert factors_swapped.status_code == 200, factors_swapped.text
    rows = client.get(f"/api/experiments/{experiment_id}/design-units").json()["units"]
    assert [row["placement"] for row in rows] == ["A2", "A1"]
    assert rows[0]["label"] == "Control"


def test_design_unit_id_filter_preserves_scope_retirement_and_etag(planning):
    client, _, _ = planning
    experiment_id, _, units = _design_seed(client)
    path = f"/api/experiments/{experiment_id}/design-units"
    selected = client.get(path, params={"unit_id": units[1]["id"]})
    assert selected.status_code == 200, selected.text
    assert selected.json()["units"] == [units[1]]
    assert selected.json()["total"] == 1
    assert selected.headers["ETag"] == client.get(path).headers["ETag"]
    batch = client.get(path, params=[("unit_ids", unit["id"]) for unit in units])
    assert batch.json()["units"] == units
    assert batch.json()["total"] == 2
    assert batch.headers["ETag"] == selected.headers["ETag"]
    conflicting = client.get(path, params={"unit_id": units[0]["id"], "unit_ids": units[1]["id"]})
    assert conflicting.status_code == 422
    assert conflicting.json()["detail"]["code"] == "unit_filter_conflict"
    oversized = client.get(path, params=[("unit_ids", str(uuid4())) for _ in range(201)])
    assert oversized.status_code == 422
    other = _create(client, key="unit-filter-other").json()["result"]["id"]
    foreign = client.get(
        f"/api/experiments/{other}/design-units", params={"unit_id": units[1]["id"]}
    )
    assert foreign.status_code == 200 and foreign.json()["total"] == 0
    assert foreign.json()["units"] == []
    foreign_batch = client.get(
        f"/api/experiments/{other}/design-units", params=[("unit_ids", unit["id"]) for unit in units]
    )
    assert foreign_batch.json()["total"] == 0 and foreign_batch.json()["units"] == []
    assert _design_edit(
        client, experiment_id, "design-units",
        {"units": [{"id": units[1]["id"], "retire": True}]},
    ).status_code == 200
    assert client.get(path, params={"unit_id": units[1]["id"]}).json()["total"] == 0
    retained = client.get(path, params={"unit_id": units[1]["id"], "include_retired": True})
    assert retained.json()["total"] == 1
    assert retained.json()["units"][0]["retired_at"] is not None


def test_design_retirements_hide_current_items_but_preserve_evidence(planning):
    client, _, _ = planning
    experiment_id, factors, units = _design_seed(client)
    cell = {
        "unit_id": units[0]["id"],
        "factor_id": factors[1]["id"],
        "kind": "planned",
        "value_categorical": "A",
    }
    assert (
        _design_edit(client, experiment_id, "conditions", {"assignments": [cell]}).status_code
        == 200
    )
    for path, key, item in [
        ("factors", "factors", factors[1]),
        ("design-units", "units", units[0]),
    ]:
        result = _design_edit(
            client, experiment_id, path, {key: [{"id": item["id"], "retire": True}]}
        )
        assert result.status_code == 200, result.text
        assert client.get(f"/api/experiments/{experiment_id}/{path}").json()["total"] == 1
        assert (
            client.get(f"/api/experiments/{experiment_id}/{path}?include_retired=true").json()[
                "total"
            ]
            == 2
        )
    retained = client.get(f"/api/experiments/{experiment_id}/conditions").json()
    assert retained["total"] == 1
    rejected = _design_edit(client, experiment_id, "conditions", {"assignments": [cell]})
    assert rejected.status_code == 409


def test_design_references_precede_permission_and_validation_is_bounded(planning):
    client, engine, actor = planning
    experiment_id, factors, units = _design_seed(client)
    with Session(engine) as db:
        db.query(WorkspaceMembership).filter(
            WorkspaceMembership.id == membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        ).update({"role_id": db.query(Role.id).filter(Role.name == "viewer").scalar()})
        db.commit()
    body = {"units": [{"id": str(uuid4()), "label": "Foreign"}]}
    hidden = _design_edit(client, experiment_id, "design-units", body)
    assert hidden.status_code == 404, hidden.text
    visible = _design_edit(
        client,
        experiment_id,
        "design-units",
        {"units": [{"id": units[0]["id"], "label": "Visible"}]},
    )
    assert visible.status_code == 403
    with Session(engine) as db:
        db.query(WorkspaceMembership).filter(
            WorkspaceMembership.id == membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        ).update({"role_id": db.query(Role.id).filter(Role.name == "scientist").scalar()})
        db.commit()
    invalid = client.put(
        f"/api/experiments/{experiment_id}/design-units",
        json={"units": [{"position": index} for index in range(150)]},
        headers={"Idempotency-Key": "design-invalid-01"},
    )
    assert invalid.status_code == 422
    detail = invalid.json()["detail"]
    assert len(detail["errors"]) == 100
    assert detail["error_total"] > 100
    oversized = client.put(
        f"/api/experiments/{experiment_id}/conditions",
        content=b" " * (4 * 1024 * 1024 + 1),
        headers={"Content-Type": "application/json"},
    )
    assert oversized.status_code == 413


def _execution_rows(engine, *, statuses=("completed",), experiment_id=None):
    from app.models.domain import Run, RunEvent

    identifiers = [uuid4() for _ in statuses]
    with Session(engine) as db:
        db.add_all(
            [
                Run(
                    id=identifier,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    experiment_id=experiment_id,
                    name=f"Execution {index}",
                    status=status,
                    data_revision=7,
                )
                for index, (identifier, status) in enumerate(
                    zip(identifiers, statuses, strict=True)
                )
            ]
        )
        db.flush()
        db.add(
            RunEvent(
                run_id=identifiers[0],
                event_type="harvest",
                event_ts_utc=datetime(2026, 9, 1, tzinfo=timezone.utc),
            )
        )
        db.commit()
    return [str(identifier) for identifier in identifiers]


def _binding_command(client, experiment_id, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        f"/api/experiments/{experiment_id}/runs",
        json=body,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
    )


def _unassign_command(client, experiment_id, run_id, *, reason="Wrong execution"):
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        f"/api/experiments/{experiment_id}/runs/{run_id}/unassign",
        json={"reason": reason},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
    )


def _transition(client, experiment_id, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        f"/api/experiments/{experiment_id}/transitions", json=body,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
    )


def _planning_role(engine, actor, role):
    actor.active_workspace.role = role
    with Session(engine) as db:
        db.query(WorkspaceMembership).filter(
            WorkspaceMembership.id == membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        ).update({"role_id": db.query(Role.id).filter(Role.name == role).scalar()})
        db.commit()


def test_lifecycle_completion_freezes_pinned_definitions_and_reopen_retains_evidence(planning):
    from app.models.domain import Unit, Run
    from sqlalchemy.exc import IntegrityError

    client, engine, _ = planning
    experiment_id, factors, units = _design_seed(client)
    with Session(engine) as db:
        catalog = db.query(Unit).filter(Unit.base_unit_id.is_(None)).order_by(Unit.id).limit(2).all()
        catalog_ids = [str(row.id) for row in catalog]
        catalog_names = {str(row.id): row.name for row in catalog}
    for index, catalog_id in enumerate(catalog_ids):
        edited = _design_edit(client, experiment_id, "factors", {"factors": [{
            "id": factors[0]["id"], "unit_id": catalog_id, "dimensionless": False,
        }]})
        assert edited.status_code == 200, edited.text
        if index == 0:
            assigned = _design_edit(client, experiment_id, "conditions", {"assignments": [{
                "unit_id": units[0]["id"], "factor_id": factors[0]["id"], "kind": "planned",
                "value_numeric": "12345678901234567890.123456789012345678",
            }]})
            assert assigned.status_code == 200, assigned.text
    run_id = _execution_rows(engine)[0]
    bound = _binding_command(client, experiment_id, {"bindings": [{"run_id": run_id, "unit_id": units[0]["id"]}]})
    assert bound.status_code == 200, bound.text
    before = client.get(f"/api/experiments/{experiment_id}")
    assert before.json()["started_at"] is not None
    body = {"action": "complete", "conclusion": "Observed a stable process.", "acknowledge_incomplete": True, "reason": "Response calculations are unavailable."}
    completed = _transition(client, experiment_id, body, key="lifecycle-complete-01", etag=before.headers["ETag"])
    assert completed.status_code == 200, completed.text
    assert completed.json()["result"]["record_revision"] == str(int(before.json()["record_revision"]) + 1)
    assert completed.json()["result"]["context_revision"] == before.json()["context_revision"]
    replay = _transition(client, experiment_id, body, key="lifecycle-complete-01", etag=before.headers["ETag"])
    assert replay.json() == completed.json() and replay.headers["Command-Replayed"] == "true"
    listed = client.get(f"/api/experiments/{experiment_id}/completion-snapshots")
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    snapshot_id = listed.json()["snapshots"][0]["id"]
    path = f"/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}"
    snapshot = client.get(path).json()
    other_id = _create(client, key="snapshot-other-parent").json()["result"]["id"]
    assert client.get(f"/api/experiments/{other_id}/completion-snapshots/{snapshot_id}").status_code == 404
    assert snapshot["response_manifest"] == {"schema_version": 1, "availability": "responses_unavailable", "responses": []}
    assert {row["unit_id"] for row in snapshot["context"]["factor_versions"] if row["kind"] == "numeric"} == set(catalog_ids)
    assert {row["id"]: row["name"] for row in snapshot["context"]["catalogue_units"]} == catalog_names
    assert snapshot["context"]["conditions"][0]["value_numeric"] == "12345678901234567890.123456789012345678"
    assert snapshot["context"]["runs"][0]["data_revision"] == "7"
    with Session(engine) as db:
        for statement in (
            "UPDATE experiment_completion_snapshots SET conclusion='Rewritten' WHERE id=:id",
            "DELETE FROM experiment_completion_snapshots WHERE id=:id",
            "INSERT INTO experiment_completion_snapshots (workspace_id,experiment_id,record_revision,context_revision,conclusion,change_id,receipt_id,actor_name,actor_principal_id,reason,context_snapshot,response_manifest,digest) SELECT workspace_id,experiment_id,record_revision+1,context_revision,conclusion,change_id,receipt_id,actor_name,actor_principal_id,reason,context_snapshot,response_manifest,repeat('g',64) FROM experiment_completion_snapshots WHERE id=:id",
        ):
            with pytest.raises(IntegrityError) as caught:
                db.execute(text(statement), {"id": snapshot_id})
                db.commit()
            assert caught.value.orig.sqlstate == "23514"
            db.rollback()
    assert _design_edit(client, experiment_id, "design-units", {"units": [{"id": units[0]["id"], "label": "Blocked"}]}).status_code == 409
    reopened = _transition(client, experiment_id, {"action": "reopen", "reason": "Follow-up review"})
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["result"]["context_revision"] == before.json()["context_revision"]
    with Session(engine) as db:
        db.query(Unit).filter(Unit.id.in_(catalog_ids)).update({"name": "Edited after completion"}, synchronize_session=False)
        db.query(Run).filter(Run.id == run_id).update({"name": "Renamed after completion"})
        db.commit()
    assert client.get(path).json() == snapshot


def test_lifecycle_requires_measurement_acknowledgment_and_rolls_back_fence_failure(planning, monkeypatch):
    from app.services.scientific_catalog import CatalogueEpochChanged
    from app.services import completion_responses

    client, engine, _ = planning
    experiment_id = _create(client).json()["result"]["id"]
    assert _transition(client, experiment_id, {"action": "start"}).status_code == 200
    body = {"action": "complete", "conclusion": "Conclusion", "acknowledge_incomplete": True, "reason": "Unavailable responses"}
    empty = _transition(client, experiment_id, body)
    assert empty.status_code == 409 and empty.json()["detail"]["code"] == "completion_requires_home_execution"
    run_id = _execution_rows(engine)[0]
    assert _binding_command(client, experiment_id, {"bindings": [{"run_id": run_id, "unit": {"sample_role": "control"}}]}).status_code == 200
    missing = _transition(client, experiment_id, {"action": "complete", "conclusion": "Conclusion"})
    assert missing.status_code == 409 and missing.json()["detail"]["code"] == "completion_acknowledgment_required"
    before = _counts(engine)

    def changed(db, epoch):
        raise CatalogueEpochChanged()

    monkeypatch.setattr(completion_responses, "fence_catalog_epoch", changed)
    conflict = _transition(client, experiment_id, body)
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "scientific_catalogue_changed"
    assert _counts(engine) == before
    assert client.get(f"/api/experiments/{experiment_id}").json()["status"] == "active"
    assert client.get(f"/api/experiments/{experiment_id}/completion-snapshots").json()["total"] == 0


def test_lifecycle_admin_archive_restore_and_legacy_classification_do_not_invent_science(planning):
    client, engine, actor = planning
    experiment_id = _create(client).json()["result"]["id"]
    body = {"action": "archive", "reason": "Study cancelled before execution"}
    assert _transition(client, experiment_id, body).status_code == 403
    _planning_role(engine, actor, "admin")
    assert _transition(client, experiment_id, body).status_code == 200
    archived = client.get(f"/api/experiments/{experiment_id}").json()
    assert archived["archived_from_status"] == "planned"
    assert archived["archived_at"] is not None and archived["started_at"] is None
    assert _transition(client, experiment_id, {"action": "restore", "reason": "Resume planning"}).status_code == 200
    assert client.get(f"/api/experiments/{experiment_id}").json()["status"] == "planned"
    legacy_id, unknown_archive_id = uuid4(), uuid4()
    with Session(engine) as db:
        db.add_all([
            Experiment(id=legacy_id, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Imported", status="legacy", legacy_status="prototype"),
            Experiment(id=unknown_archive_id, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Old archive", status="archived"),
        ])
        db.commit()
    classified = _transition(client, legacy_id, {"action": "classify_legacy", "target_status": "completed", "reason": "Historical record reviewed"})
    assert classified.status_code == 200, classified.text
    historic = client.get(f"/api/experiments/{legacy_id}").json()
    assert historic["status"] == "completed" and historic["legacy_status"] is None
    assert historic["started_at"] is None and historic["completed_at"] is None
    assert client.get(f"/api/experiments/{legacy_id}/completion-snapshots").json()["total"] == 0
    assert _transition(client, unknown_archive_id, {"action": "restore", "reason": "Historical restore"}).status_code == 422
    restored = _transition(client, unknown_archive_id, {"action": "restore", "reason": "Explicit active classification", "restore_as": "active"})
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/experiments/{unknown_archive_id}").json()["started_at"] is None


def test_reference_intervals_preserve_homes_and_archived_evidence(planning):
    from app.models.domain import Run

    client, engine, _ = planning
    experiment_id = _create(client).json()["result"]["id"]
    run_id = _execution_rows(engine, statuses=("archived",))[0]
    path = f"/api/experiments/{experiment_id}/reference-runs"
    body = {"run_id": run_id, "label": "Historical benchmark", "position": 1}

    def add():
        return client.post(path, json=body, headers={"Idempotency-Key": str(uuid4()), "If-Match": client.get(f"/api/experiments/{experiment_id}").headers["ETag"]})

    assert add().status_code == 200
    first = client.get(path).json()["references"][0]
    assert first["historical"] is True
    assert client.get(f"/api/experiments/{experiment_id}").json()["status"] == "planned"
    assert add().json()["result"]["record_revision"] == "2"
    removed = client.post(f"{path}/{run_id}/remove", headers={"Idempotency-Key": str(uuid4()), "If-Match": client.get(f"/api/experiments/{experiment_id}").headers["ETag"]})
    assert removed.status_code == 200, removed.text
    assert client.get(path).json()["total"] == 0
    assert add().status_code == 200
    assert client.get(path).json()["references"][0]["id"] != first["id"]
    assert client.get(path, params={"include_removed": True}).json()["total"] == 2
    with Session(engine) as db:
        run = db.query(Run).filter(Run.id == run_id).one()
        assert run.experiment_id is None and run.data_revision == 7


def test_binding_activation_replay_unassign_and_rebind_preserve_execution_and_plan(planning):
    from app.models.domain import (
        ConditionAssignment,
        ExperimentDesignUnit,
        ExperimentUnitBinding,
        Run,
        RunEvent,
    )

    client, engine, _ = planning
    experiment_id, factors, units = _design_seed(client)
    runs = _execution_rows(engine, statuses=("completed", "completed", "completed"))
    condition = _design_edit(
        client,
        experiment_id,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": units[0]["id"],
                    "factor_id": factors[0]["id"],
                    "kind": "planned",
                    "value_numeric": "7.2",
                }
            ]
        },
    )
    assert condition.status_code == 200
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    body = {"bindings": [{"run_id": runs[0], "unit_id": units[0]["id"]}]}
    bound = _binding_command(client, experiment_id, body, key="binding-first-01", etag=etag)
    assert bound.status_code == 200, bound.text
    detail = client.get(f"/api/experiments/{experiment_id}").json()
    assert detail["status"] == "active"
    assert detail["bound_unit_count"] == 1
    assert detail["record_revision"] == detail["context_revision"] == "5"
    replay = _binding_command(client, experiment_id, body, key="binding-first-01", etag=etag)
    assert replay.json() == bound.json()
    assert replay.headers["Command-Replayed"] == "true"
    noop = _binding_command(client, experiment_id, body)
    assert noop.json()["result"] == bound.json()["result"]
    inline = _binding_command(
        client,
        experiment_id,
        {
            "bindings": [
                {"run_id": runs[1], "unit": {"label": "New slot", "sample_role": "treatment"}}
            ]
        },
    )
    assert inline.status_code == 200, inline.text
    unassigned = _unassign_command(
        client, experiment_id, runs[0], reason="Culture belongs elsewhere"
    )
    assert unassigned.status_code == 200, unassigned.text
    repeated = _unassign_command(client, experiment_id, runs[0])
    assert repeated.json()["result"] == unassigned.json()["result"]
    rebound = _binding_command(
        client, experiment_id, {"bindings": [{"run_id": runs[2], "unit_id": units[0]["id"]}]}
    )
    assert rebound.status_code == 200, rebound.text
    with Session(engine) as db:
        execution = db.get(Run, runs[0])
        assert execution.experiment_id is None
        assert execution.data_revision == 7
        assert db.query(RunEvent).filter(RunEvent.run_id == execution.id).count() == 1
        unit = db.get(ExperimentDesignUnit, units[0]["id"])
        assert str(unit.current_run_id) == runs[2]
        assert (unit.sample_role, unit.label, unit.placement) == ("control", "Control", "A1")
        assert (
            db.query(ConditionAssignment).filter(ConditionAssignment.unit_id == unit.id).count()
            == 1
        )
        intervals = db.query(ExperimentUnitBinding).order_by(ExperimentUnitBinding.created_at).all()
        assert len(intervals) == 3
        closed = next(row for row in intervals if str(row.run_id) == runs[0])
        assert closed.bound_change_id is not None and closed.unbound_change_id is not None
        assert closed.unbound_at >= closed.bound_at
        change = db.get(ExperimentChange, closed.unbound_change_id)
        assert change.reason == "Culture belongs elsewhere"
        assert db.query(Run).filter(Run.data_revision != 7).count() == 0


def test_binding_batch_conflicts_roll_back_and_hide_wrong_parent_units(planning):
    from app.models.domain import Run

    client, engine, _ = planning
    experiment_id, _, units = _design_seed(client)
    other = _create(client, key="another-study-01").json()["result"]["id"]
    free_run = _execution_rows(engine)[0]
    owned_run = _execution_rows(engine, experiment_id=other)[0]
    counts = _counts(engine)
    refused = _binding_command(
        client,
        experiment_id,
        {
            "bindings": [
                {"run_id": free_run, "unit_id": units[0]["id"]},
                {"run_id": owned_run, "unit_id": units[1]["id"]},
            ]
        },
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "run_home_conflict"
    assert _counts(engine) == counts
    with Session(engine) as db:
        assert db.get(Run, free_run).experiment_id is None
        assert str(db.get(Run, owned_run).experiment_id) == other
    hidden = _binding_command(
        client, other, {"bindings": [{"run_id": free_run, "unit_id": units[0]["id"]}]}
    )
    assert hidden.status_code == 404
    assert _counts(engine) == counts


def test_binding_running_and_archived_execution_rules_preserve_historical_noops(planning):
    from app.models.domain import Run

    client, engine, _ = planning
    experiment_id, _, units = _design_seed(client)
    running, archived = _execution_rows(engine, statuses=("running", "archived"))
    refused = _binding_command(
        client, experiment_id, {"bindings": [{"run_id": archived, "unit_id": units[1]["id"]}]}
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "run_archived"
    body = {"bindings": [{"run_id": running, "unit_id": units[0]["id"]}]}
    bound = _binding_command(client, experiment_id, body)
    assert bound.status_code == 200, bound.text
    assert _unassign_command(client, experiment_id, running).status_code == 409
    with Session(engine) as db:
        db.get(Run, running).status = "archived"
        db.commit()
    noop = _binding_command(client, experiment_id, body)
    assert noop.status_code == 200
    assert noop.json()["result"] == bound.json()["result"]
    assert _unassign_command(client, experiment_id, running).status_code == 409


def test_binding_replay_rechecks_live_role_and_foreign_run_visibility(planning):
    client, engine, _ = planning
    experiment_id, _, units = _design_seed(client)
    run_id = _execution_rows(engine)[0]
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    body = {"bindings": [{"run_id": run_id, "unit_id": units[0]["id"]}]}
    assert (
        _binding_command(client, experiment_id, body, key="binding-role-01", etag=etag).status_code
        == 200
    )
    with Session(engine) as db:
        db.get(
            WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        ).role_id = db.query(Role.id).filter(Role.name == "viewer").scalar()
        db.commit()
    assert (
        _binding_command(client, experiment_id, body, key="binding-role-01", etag=etag).status_code
        == 403
    )
    hidden = _binding_command(
        client, experiment_id, {"bindings": [{"run_id": str(uuid4()), "unit_id": units[0]["id"]}]}
    )
    assert hidden.status_code == 404


def _move_request(client, moves, *, revisions=None, key=None):
    if revisions is None:
        parents = {
            value for item in moves
            for value in (item["experiment_id"], item["expected_home_experiment_id"])
            if value is not None
        }
        revisions = {
            value: client.get(f"/api/experiments/{value}").json()["record_revision"]
            for value in parents
        }
    body = {"reason": "Correct study membership", "moves": moves, "expected_revisions": revisions}
    response = client.post(
        "/api/experiments/move-runs", json=body,
        headers={"Idempotency-Key": key or str(uuid4())},
    )
    return response, body


def test_move_atomic_swap_retains_source_plan_history_and_grouped_replay(planning):
    from app.models.domain import (
        CommandReceiptExperiment, ExperimentDesignUnit, ExperimentUnitBinding, Run, RunEvent,
    )

    client, engine, _ = planning
    parents = [_create(client, key=str(uuid4())).json()["result"]["id"] for _ in range(2)]
    runs = _execution_rows(engine, statuses=("completed", "completed"))
    units = []
    for index, parent in enumerate(parents):
        bound = _binding_command(client, parent, {"bindings": [{
            "run_id": runs[index], "unit": {"sample_role": "control", "label": f"Slot {index}"},
        }]})
        assert bound.status_code == 200, bound.text
        units.append(client.get(f"/api/experiments/{parent}/design-units").json()["units"][0]["id"])
    before_counts = _counts(engine)
    moved, body = _move_request(client, [{
        "run_id": runs[index], "expected_home_experiment_id": parents[index],
        "experiment_id": parents[1 - index], "unit_id": units[1 - index],
    } for index in range(2)], key="swap-two-parents")
    assert moved.status_code == 200, moved.text
    assert "ETag" not in moved.headers
    refs = moved.json()["result"]["experiments"]
    assert [row["id"] for row in refs] == sorted(parents)
    assert all(row["record_revision"] == row["context_revision"] == "3" for row in refs)
    assert _counts(engine) == tuple(a + b for a, b in zip(before_counts, (0, 2, 1, 2), strict=True))
    with Session(engine) as db:
        for index, run_id in enumerate(runs):
            run = db.get(Run, run_id)
            assert str(run.experiment_id) == parents[1 - index]
            assert run.data_revision == 7
            unit = db.get(ExperimentDesignUnit, units[index])
            assert str(unit.current_run_id) == runs[1 - index]
            assert unit.label == f"Slot {index}"
            assert unit.sample_role == "control"
        assert db.query(RunEvent).count() == 1
        assert db.query(ExperimentUnitBinding).count() == 4
        assert db.query(ExperimentUnitBinding).filter(ExperimentUnitBinding.unbound_at.is_(None)).count() == 2
        assert db.query(CommandReceiptExperiment).filter(
            CommandReceiptExperiment.receipt_id == moved.json()["receipt_id"]
        ).count() == 2
    replay = client.post("/api/experiments/move-runs", json=body, headers={"Idempotency-Key": "swap-two-parents"})
    assert replay.status_code == 200 and replay.json() == moved.json(), replay.text
    assert replay.headers["Command-Replayed"] == "true"
    noop, _ = _move_request(client, [{
        "run_id": runs[index], "expected_home_experiment_id": parents[1 - index],
        "experiment_id": parents[1 - index], "unit_id": units[1 - index],
    } for index in range(2)])
    assert noop.status_code == 200, noop.text
    assert noop.json()["result"]["experiments"] == refs


def test_move_preconditions_rollback_privacy_and_live_replay(planning):
    from app.models.domain import Run

    client, engine, actor = planning
    source = _create(client, key=str(uuid4())).json()["result"]["id"]
    destination = _create(client, key=str(uuid4())).json()["result"]["id"]
    runs = _execution_rows(engine, statuses=("completed", "running"), experiment_id=source)
    moves = [{"run_id": run, "expected_home_experiment_id": source,
              "experiment_id": destination, "unit": {"sample_role": "treatment"}} for run in runs]
    for revisions, status in [({}, 422), ({source: "0", destination: "0"}, 412)]:
        response, _ = _move_request(client, moves, revisions=revisions)
        assert response.status_code == status, response.text
    missing = client.post("/api/experiments/move-runs", json={"reason": "Correction", "moves": moves},
                          headers={"Idempotency-Key": str(uuid4())})
    assert missing.status_code == 428, missing.text
    counts = _counts(engine)
    rejected, _ = _move_request(client, moves)
    assert rejected.status_code == 409, rejected.text
    assert _counts(engine) == counts
    with Session(engine) as db:
        assert all(str(db.get(Run, run_id).experiment_id) == source for run_id in runs)
        db.get(Run, runs[1]).status = "completed"
        db.commit()
    moved, body = _move_request(client, moves, key="move-live-replay")
    assert moved.status_code == 200, moved.text
    wrong_home = [{**moves[0], "expected_home_experiment_id": source}]
    conflict, _ = _move_request(client, wrong_home)
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "run_home_changed"
    _planning_role(engine, actor, "viewer")
    denied = client.post("/api/experiments/move-runs", json=body,
                         headers={"Idempotency-Key": "move-live-replay"})
    assert denied.status_code == 403
    hidden = [{**moves[0], "experiment_id": str(uuid4())}]
    response, _ = _move_request(client, hidden, revisions={source: "1"})
    assert response.status_code == 404
    _planning_role(engine, actor, "scientist")
    with Session(engine) as db:
        db.delete(db.get(Experiment, source))
        db.commit()
    gone = client.post("/api/experiments/move-runs", json=body,
                       headers={"Idempotency-Key": "move-live-replay"})
    assert gone.status_code == 404


def test_move_reference_removal_requires_acknowledgment_and_retains_evidence(planning):
    from app.models.domain import ExperimentReferenceRun, Run

    client, engine, _ = planning
    source = _create(client, key=str(uuid4())).json()["result"]["id"]
    destination = _create(client, key=str(uuid4())).json()["result"]["id"]
    run = _execution_rows(engine, experiment_id=source)[0]
    etag = client.get(f"/api/experiments/{destination}").headers["ETag"]
    reference = client.post(f"/api/experiments/{destination}/reference-runs",
                            json={"run_id": run, "label": "Comparator", "position": 1},
                            headers={"Idempotency-Key": str(uuid4()), "If-Match": etag})
    assert reference.status_code == 200, reference.text
    move = {"run_id": run, "expected_home_experiment_id": source,
            "experiment_id": destination, "unit": {"sample_role": "blank"}}
    rejected, _ = _move_request(client, [move])
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "reference_removal_required"
    accepted, _ = _move_request(client, [{**move, "acknowledge_reference_removal": True}])
    assert accepted.status_code == 200, accepted.text
    with Session(engine) as db:
        retained = db.query(ExperimentReferenceRun).one()
        assert retained.removed_at is not None and retained.removed_change_id is not None
        assert retained.label == "Comparator"
        assert str(db.get(Run, run).experiment_id) == destination
        assert db.get(Run, run).data_revision == 7
    detail = client.get(f"/api/experiments/{destination}").json()
    assert detail["status"] == "active" and detail["started_at"] is not None


def test_disabled_planning_refuses_new_commands_and_receipt_replay_but_keeps_reads(planning, monkeypatch):
    client, engine, _ = planning
    created = _create(client)
    assert created.status_code == 201, created.text
    counts = _counts(engine)
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "false")
    for response in [_create(client), _create(client, key="disabled-new-command")]:
        assert response.status_code == 404, response.text
        assert response.json()["detail"]["code"] == "capability_unavailable"
    assert _counts(engine) == counts
    identifier = created.json()["result"]["id"]
    assert client.get(f"/api/experiments/{identifier}").status_code == 200
    assert client.get(f"/api/experiments/{identifier}/activity").status_code == 200


def _duplicate_command(client, source, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{source}").headers["ETag"]
    return client.post(f"/api/experiments/{source}/duplicate", json=body,
                       headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag})


def test_duplicate_selected_planned_values_pin_fresh_versions_without_execution_evidence(planning):
    from app.models.domain import ConditionAssignment, FactorDefinitionVersion, Run

    client, engine, _ = planning
    source, factors, units = _design_seed(client)
    assigned = _design_edit(client, source, "conditions", {"assignments": [
        {"unit_id": units[0]["id"], "factor_id": factors[0]["id"], "kind": "planned", "value_numeric": "7.20"},
        {"unit_id": units[0]["id"], "factor_id": factors[0]["id"], "kind": "recorded", "value_numeric": "7.10", "provenance": "Logbook"},
    ]})
    assert assigned.status_code == 200, assigned.text
    renamed = _design_edit(client, source, "factors", {"factors": [{"id": factors[0]["id"], "name": "Current pH name"}]})
    assert renamed.status_code == 200, renamed.text
    run_id = _execution_rows(engine)[0]
    bound = _binding_command(client, source, {"bindings": [{"run_id": run_id, "unit_id": units[0]["id"]}]})
    assert bound.status_code == 200, bound.text
    body = {"name": "Follow-up", "unit_ids": [units[0]["id"]]}
    etag = client.get(f"/api/experiments/{source}").headers["ETag"]
    created = _duplicate_command(client, source, body, key="duplicate-selected", etag=etag)
    assert created.status_code == 201, created.text
    destination = created.json()["result"]["id"]
    detail = client.get(f"/api/experiments/{destination}").json()
    assert detail["status"] == "planned" and detail["predecessor_id"] == source
    assert detail["record_revision"] == detail["context_revision"] == "1"
    assert detail["run_count"] == detail["bound_unit_count"] == 0
    assert detail["started_at"] is None and detail["completed_at"] is None
    assert detail["owner_membership_id"] is None
    copied = client.get(f"/api/experiments/{destination}/design-units").json()["units"]
    assert len(copied) == 1 and copied[0]["id"] != units[0]["id"]
    assert copied[0]["label"] == "Control" and copied[0]["placement"] == "A1"
    with Session(engine) as db:
        conditions = db.query(ConditionAssignment).filter(ConditionAssignment.experiment_id == destination).all()
        assert len(conditions) == 1 and conditions[0].kind == "planned"
        assert str(conditions[0].value_numeric) == "7.20"
        pinned = db.get(FactorDefinitionVersion, conditions[0].factor_version_id)
        assert pinned.name == "pH"
        latest = db.query(FactorDefinitionVersion).filter(FactorDefinitionVersion.factor_id == pinned.factor_id).order_by(FactorDefinitionVersion.version.desc()).first()
        assert latest.name == "Current pH name" and latest.id != pinned.id
        assert str(pinned.factor_id) not in {row["id"] for row in factors}
        assert str(db.get(Run, run_id).experiment_id) == source
        assert db.get(Run, run_id).data_revision == 7
    replay = _duplicate_command(client, source, body, key="duplicate-selected", etag=etag)
    assert replay.json() == created.json() and replay.headers["Command-Replayed"] == "true"
    assert client.get(f"/api/experiments/{destination}/completion-snapshots").json()["total"] == 0


def test_duplicate_references_are_explicit_and_source_selection_is_scoped(planning):
    client, engine, _ = planning
    source, _, units = _design_seed(client)
    run = _execution_rows(engine)[0]
    reference = client.post(f"/api/experiments/{source}/reference-runs",
        json={"run_id": run, "label": "Baseline", "position": 1},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": client.get(f"/api/experiments/{source}").headers["ETag"]})
    assert reference.status_code == 200, reference.text
    for copy in (False, True):
        created = _duplicate_command(client, source, {"name": "Follow-up", "copy_references": copy})
        assert created.status_code == 201, created.text
        destination = created.json()["result"]["id"]
        references = client.get(f"/api/experiments/{destination}/reference-runs").json()
        assert references["total"] == int(copy)
        if copy:
            assert references["references"][0]["label"] == "Baseline"
    hidden = _duplicate_command(client, source, {"name": "Hidden", "unit_ids": [str(uuid4())]})
    assert hidden.status_code == 404
    stale = _duplicate_command(client, source, {"name": "Stale"}, etag='"experiment:stale:0"')
    assert stale.status_code == 412
    retired = _design_edit(client, source, "design-units", {"units": [{"id": units[0]["id"], "retire": True}]})
    assert retired.status_code == 200
    assert _duplicate_command(client, source, {"name": "Retired", "unit_ids": [units[0]["id"]]}).status_code == 409


def test_export_selection_paging_and_typed_formula_safe_csv(planning):
    import csv
    import io
    from app.models.domain import ExperimentDesignUnit

    client, engine, _ = planning
    source, factors, units = _design_seed(client)
    assert _design_edit(client, source, "design-units", {"units": [{"id": units[0]["id"], "label": "=SUM(A1:A2)"}]}).status_code == 200
    assigned = _design_edit(client, source, "conditions", {"assignments": [
        {"unit_id": units[0]["id"], "factor_id": factors[0]["id"], "kind": "planned", "value_numeric": "-7.20"},
        {"unit_id": units[0]["id"], "factor_id": factors[0]["id"], "kind": "recorded", "value_numeric": "-7.10", "provenance": "=external()"},
    ]})
    assert assigned.status_code == 200, assigned.text
    with Session(engine) as db:
        db.add_all([ExperimentDesignUnit(workspace_id=DEVELOPMENT_SANDBOX_ID, experiment_id=source,
                    position=index, sample_role="blank") for index in range(3, 206)])
        db.commit()
    page = client.get(f"/api/experiments/{source}/export")
    assert page.status_code == 200, page.text
    selection = page.json()["selection"]
    assert selection["total_units"] == 205 and selection["selected_units"] == selection["limit"] == 50
    assert selection["has_more"] is True and selection["mode"] == "page"
    assert len(page.json()["context"]["design_units"]) == 50
    params = {"format": "csv", "unit_ids": units[0]["id"]}
    exported = client.get(f"/api/experiments/{source}/export", params=params)
    assert exported.status_code == 200, exported.text
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert len(rows) == 2 and {row["condition_kind"] for row in rows} == {"planned", "recorded"}
    assert {row["value_numeric"] for row in rows} == {"-7.20", "-7.10"}
    assert all(row["unit_label"] == "'=SUM(A1:A2)" for row in rows)
    assert next(row for row in rows if row["condition_kind"] == "recorded")["provenance"] == "'=external()"
    assert all(row["selection_mode"] == "explicit" and row["total_units"] == "205" for row in rows)
    assert exported.headers["Cache-Control"] == "private, no-store"
    missing = client.get(f"/api/experiments/{source}/export", params={"unit_ids": str(uuid4())})
    assert missing.status_code == 404
    assert client.get(f"/api/experiments/{source}/export?limit=201").status_code == 422
    assert client.get(f"/api/experiments/{source}/export", params={**params, "offset": 1}).status_code == 422


def test_historical_export_uses_only_frozen_names_units_and_execution_revisions(planning):
    from app.models.domain import Unit, Run

    client, engine, _ = planning
    source, factors, units = _design_seed(client)
    with Session(engine) as db:
        native = db.query(Unit).filter(Unit.base_unit_id.is_(None)).order_by(Unit.id).first()
        unit_id, old_symbol = str(native.id), native.symbol
    edited = _design_edit(client, source, "factors", {"factors": [{"id": factors[0]["id"], "unit_id": unit_id, "dimensionless": False}]})
    assert edited.status_code == 200, edited.text
    assigned = _design_edit(client, source, "conditions", {"assignments": [{"unit_id": units[0]["id"], "factor_id": factors[0]["id"], "kind": "planned", "value_numeric": "1.25"}]})
    assert assigned.status_code == 200, assigned.text
    run = _execution_rows(engine)[0]
    assert _binding_command(client, source, {"bindings": [{"run_id": run, "unit_id": units[0]["id"]}]}).status_code == 200
    completed = _transition(client, source, {"action": "complete", "conclusion": "Original conclusion", "acknowledge_incomplete": True, "reason": "Responses unavailable"})
    assert completed.status_code == 200, completed.text
    snapshot = client.get(f"/api/experiments/{source}/completion-snapshots").json()["snapshots"][0]["id"]
    params = {"completion_snapshot_id": snapshot, "unit_ids": units[0]["id"]}
    original = client.get(f"/api/experiments/{source}/export", params=params)
    assert original.status_code == 200, original.text
    with Session(engine) as db:
        db.get(Experiment, source).name = "Changed live title"
        db.get(Unit, unit_id).symbol = "later-symbol"
        db.get(Run, run).name = "Changed run"
        db.commit()
    later = client.get(f"/api/experiments/{source}/export", params=params)
    assert later.json() == original.json()
    assert later.json()["completion"]["conclusion"] == "Original conclusion"
    assert later.json()["context"]["runs"][0]["data_revision"] == "7"
    assert later.json()["context"]["catalogue_units"][0]["symbol"] == old_symbol
    current = client.get(f"/api/experiments/{source}/export", params={"unit_ids": units[0]["id"]})
    assert current.json()["context"]["experiment"]["name"] == "Changed live title"
    assert current.json()["context"]["catalogue_units"][0]["symbol"] == "later-symbol"
    hidden = _create(client, key=str(uuid4())).json()["result"]["id"]
    assert client.get(f"/api/experiments/{hidden}/export", params=params).status_code == 404


def test_matrix_export_refuses_mixed_selectors_and_original_unavailable_milestones(planning, monkeypatch):
    from app.services import experiment_export

    client, engine, _ = planning
    source, _, units = _design_seed(client)
    run = _execution_rows(engine)[0]
    assert _binding_command(client, source, {"bindings": [{"run_id": run, "unit_id": units[0]["id"]}]}).status_code == 200
    completed = _transition(client, source, {"action": "complete", "conclusion": "Original conclusion",
                                             "acknowledge_incomplete": True, "reason": "Responses unavailable"})
    assert completed.status_code == 200, completed.text
    snapshot = client.get(f"/api/experiments/{source}/completion-snapshots").json()["snapshots"][0]["id"]
    path = f"/api/experiments/{source}/export"
    unavailable = client.get(path, params={"representation": "matrix", "completion_snapshot_id": snapshot})
    assert unavailable.status_code == 409, unavailable.text
    assert unavailable.json()["detail"]["code"] == "completion_responses_unavailable"
    assert unavailable.headers["Cache-Control"] == "private, no-store"
    design = client.get(path, params={"completion_snapshot_id": snapshot})
    assert design.status_code == 200, design.text
    assert design.json()["response_manifest"]["availability"] == "responses_unavailable"
    for params in ({"representation": "matrix", "unit_ids": units[0]["id"]},
                   {"representation": "matrix", "include_retired": "true"},
                   {"representation": "matrix", "run_ids": [run, run]},
                   {"response_ids": str(uuid4())}, {"direction": "desc"}):
        refused = client.get(path, params=params)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "invalid_export_selection"
        assert refused.headers["Cache-Control"] == "private, no-store"
    current = client.get(path, params={"representation": "matrix"})
    assert current.status_code == 200, current.text
    assert current.json()["matrix"] == client.get(f"/api/experiments/{source}/matrix").json()
    assert current.json()["source"] == {"kind": "current", "experiment_id": source,
                                        "record_revision": current.json()["matrix"]["record_revision"],
                                        "context_revision": current.json()["matrix"]["context_revision"],
                                        "completion_snapshot_id": None}
    other = _create(client, key=str(uuid4())).json()["result"]["id"]
    foreign = client.get(f"/api/experiments/{other}/export",
                         params={"representation": "matrix", "completion_snapshot_id": snapshot})
    assert foreign.status_code == 404 and foreign.json()["detail"] == {"code": "not_found"}
    unknown = client.get(path, params={"representation": "matrix", "completion_snapshot_id": str(uuid4())})
    assert unknown.status_code == 404 and unknown.json()["detail"] == {"code": "not_found"}
    monkeypatch.setattr(experiment_export, "MANIFEST_BYTES", 200)
    for form in ("json", "csv"):
        oversized = client.get(path, params={"representation": "matrix", "format": form})
        assert oversized.status_code == 413, oversized.text


def test_duplicate_legacy_selection_requires_explicit_type_and_sample_roles(planning):
    from app.models.domain import ExperimentDesignUnit

    client, engine, _ = planning
    source = _create(client).json()["result"]["id"]
    identifiers = [uuid4() for _ in range(501)]
    with Session(engine) as db:
        db.get(Experiment, source).experiment_type = "unknown"
        db.add_all([ExperimentDesignUnit(id=identifier, workspace_id=DEVELOPMENT_SANDBOX_ID,
                    experiment_id=source, position=index + 1, sample_role="unclassified")
                    for index, identifier in enumerate(identifiers)])
        db.commit()
    missing_type = _duplicate_command(client, source, {"name": "Follow-up"})
    assert missing_type.status_code == 422, missing_type.text
    whole = _duplicate_command(client, source, {"name": "Follow-up", "experiment_type": "other"})
    assert whole.status_code == 409, whole.text
    body = {"name": "Follow-up", "experiment_type": "other", "unit_ids": [str(identifiers[0])]}
    assert _duplicate_command(client, source, body).status_code == 422
    classified = _duplicate_command(client, source, {**body, "sample_role_overrides": {str(identifiers[0]): "control"}})
    assert classified.status_code == 201, classified.text
    copied = client.get(f'/api/experiments/{classified.json()["result"]["id"]}/design-units').json()["units"]
    assert len(copied) == 1 and copied[0]["sample_role"] == "control"
    assert _duplicate_command(client, source, {**body, "sample_role_overrides": {str(identifiers[1]): "control"}}).status_code == 422
    assert _duplicate_command(client, source, {**body, "sample_role_overrides": {str(uuid4()): "control"}}).status_code == 404


def test_current_export_keeps_one_snapshot_during_catalogue_and_design_changes(planning, monkeypatch):
    from app.models.domain import Unit, ExperimentDesignUnit
    from app.services import experiment_export

    client, engine, _ = planning
    source, factors, units = _design_seed(client)
    with Session(engine) as db:
        native = db.query(Unit).filter(Unit.base_unit_id.is_(None)).order_by(Unit.id).first()
        unit_id, old_symbol = str(native.id), native.symbol
    assert _design_edit(client, source, "factors", {"factors": [{"id": factors[0]["id"], "unit_id": unit_id, "dimensionless": False}]}).status_code == 200
    original = experiment_export._current_context

    def concurrent_edit(db, experiment, selected):
        with Session(engine) as writer:
            writer.get(Unit, unit_id).symbol = "concurrent-symbol"
            writer.get(ExperimentDesignUnit, units[0]["id"]).label = "Concurrent label"
            parent = writer.get(Experiment, source)
            parent.name = "Concurrent title"
            parent.record_revision += 1
            parent.context_revision += 1
            writer.commit()
        return original(db, experiment, selected)

    monkeypatch.setattr(experiment_export, "_current_context", concurrent_edit)
    response = client.get(f"/api/experiments/{source}/export", params={"unit_ids": units[0]["id"]})
    assert response.status_code == 200, response.text
    context = response.json()["context"]
    assert context["experiment"]["name"] == "pH screen"
    assert context["design_units"][0]["label"] == "Control"
    assert context["catalogue_units"][0]["symbol"] == old_symbol
    assert response.json()["source"]["record_revision"] == context["experiment"]["record_revision"]
    monkeypatch.setattr(experiment_export, "_current_context", original)
    refreshed = client.get(f"/api/experiments/{source}/export", params={"unit_ids": units[0]["id"]})
    assert refreshed.json()["context"]["catalogue_units"][0]["symbol"] == "concurrent-symbol"
    assert refreshed.json()["context"]["design_units"][0]["label"] == "Concurrent label"


def test_export_catalogue_chain_enforces_one_cumulative_context_budget(planning, monkeypatch):
    from app.models.domain import Unit
    from app.services import experiment_export

    client, engine, _ = planning
    source, factors, _ = _design_seed(client)
    identifiers = [uuid4() for _ in range(20)]
    with Session(engine) as db:
        for index, identifier in enumerate(identifiers):
            db.add(Unit(id=identifier, symbol=f"chain-{index}", name="Catalogue chain " + "x" * 80,
                        unit_type="budget-test", conversion_factor_numerator=1,
                        conversion_factor_denominator=1,
                        base_unit_id=identifiers[index - 1] if 0 < index < 19 else None))
            db.flush()
        db.commit()
    edited = _design_edit(client, source, "factors", {"factors": [{
        "id": factors[0]["id"], "unit_id": str(identifiers[-1]), "dimensionless": False,
    }]})
    assert edited.status_code == 200, edited.text
    with Session(engine) as db:
        db.get(Unit, identifiers[-1]).base_unit_id = identifiers[-2]
        db.commit()
    original = experiment_export._rows
    catalogue_reads = []

    def count_catalogue_reads(db, statement):
        if statement.get_final_froms()[0].name == "units":
            catalogue_reads.append(True)
        return original(db, statement)

    monkeypatch.setattr(experiment_export, "_rows", count_catalogue_reads)
    monkeypatch.setattr(experiment_export, "CONTEXT_BYTES", 5000)
    response = client.get(f"/api/experiments/{source}/export")
    assert response.status_code == 413, response.text
    assert response.json()["detail"]["code"] == "context_snapshot_too_large"
    assert 1 <= len(catalogue_reads) < len(identifiers)


def _destination_upload(client, experiment_id, unit_id, *, key=None, etag=None, content=None, **data):
    import json

    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        "/api/upload",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
        data={"destination": json.dumps({"experiment_id": experiment_id, "unit_id": unit_id}),
              "timezone": "UTC", **data},
        files={"file": ("planned.csv", content or b"Time (h),OD 600\n0,0.1\n1,0.2\n", "text/csv")},
    )


def _destination_fixture(planning, monkeypatch, tmp_path):
    from app.api.endpoints import upload

    client, engine, actor = planning
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    experiment_id, _, units = _design_seed(client)
    return client, engine, actor, experiment_id, units[0]["id"]


@pytest.mark.parametrize("file_kind", ["timeseries", "assay"])
def test_destination_upload_publishes_binding_with_science(planning, monkeypatch, tmp_path, file_kind):
    from app.models.domain import (
        DataSource, ExperimentDesignUnit, ExperimentUnitBinding, IngestionJob,
        IngestionUploadDestination, Measurement, Run, AssayResult, Sample,
    )
    from app.workers.ingestion import IngestionWorker

    client, engine, _, experiment_id, unit_id = _destination_fixture(planning, monkeypatch, tmp_path)
    with Session(engine) as db:
        membership = db.get(WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID))
        membership.role_id = db.query(Role.id).filter_by(name="technician").scalar()
        db.commit()
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    content = (b"sample_code,sample_time_hours,analyte,value,unit\nS1,0,glucose,1,g/L\nS2,1,glucose,2,g/L\n"
               if file_kind == "assay" else None)
    queued = _destination_upload(client, experiment_id, unit_id, key="destination-upload", etag=etag, content=content, file_kind=file_kind)
    assert queued.status_code == 202, queued.text
    assert queued.json()["expected_record_revision"] == "3"
    job_id = queued.json()["job_id"]
    before = _counts(engine)
    with Session(engine) as db:
        experiment = db.get(Experiment, experiment_id)
        intent = db.query(IngestionUploadDestination).filter_by(job_id=job_id).one()
        run_id = intent.run_id
        assert experiment.status == "planned" and experiment.record_revision == 3
        assert db.get(ExperimentDesignUnit, unit_id).current_run_id is None
        assert db.get(Run, run_id).experiment_id is None
        assert db.query(ExperimentUnitBinding).count() == 0
        assert db.query(Measurement).count() == 0
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    with Session(engine) as db:
        experiment = db.get(Experiment, experiment_id)
        assert experiment.status == "active"
        assert (experiment.record_revision, experiment.context_revision) == (4, 4)
        assert db.get(Run, run_id).experiment_id == experiment.id
        assert db.get(Run, run_id).data_revision == 1
        assert db.get(ExperimentDesignUnit, unit_id).current_run_id == run_id
        assert db.query(ExperimentUnitBinding).count() == 1
        if file_kind == "timeseries":
            assert db.query(Measurement).filter_by(run_id=run_id).count() == 2
        else:
            assert db.query(AssayResult).join(Sample).filter(Sample.run_id == run_id).count() == 2
        assert db.get(IngestionJob, job_id).status == "completed"
        assert db.query(DataSource).filter_by(run_id=run_id).count() == 1
    detail = client.get(f"/api/ingestions/{job_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["result"]["destination"]["record_revision"] == "4"
    assert "api_key_fingerprint" not in detail.text and "destination_intent_id" not in detail.text
    replay = _destination_upload(client, experiment_id, unit_id, key="destination-upload", etag=etag, content=content, file_kind=file_kind)
    assert replay.status_code == 202 and replay.json() == queued.json(), replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert _counts(engine)[2] == before[2]
    mismatch = _destination_upload(client, experiment_id, unit_id, key="destination-upload", etag=etag,
                                   content=b"Time (h),OD 600\n0,0.3\n")
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "idempotency_key_mismatch"
    assert len(list(tmp_path.rglob("*.csv"))) == 1
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("failure,exception_type", [
    ("stale", UploadDestinationError),
    ("retired", UploadDestinationError),
    ("revoked", UploadDestinationError),
    ("demoted", UploadDestinationError),
    ("archived", UploadDestinationError),
    ("capacity", UploadDestinationError),
    ("flag", UploadDestinationError),
    ("flag_at_commit", UploadDestinationError),
    ("empty", CurationValidationError),
    ("audit", RuntimeError),
    ("lease", RuntimeError),
])
def test_destination_upload_failures_leave_no_binding(
    planning, monkeypatch, tmp_path, failure, exception_type
):
    from app.models.domain import ExperimentDesignUnit, ExperimentUnitBinding, IngestionJob, IngestionUploadDestination, Measurement, Run
    from app.services.ingestion_pipeline import IngestionPipeline
    from app.workers.ingestion import IngestionWorker

    client, engine, _, experiment_id, unit_id = _destination_fixture(planning, monkeypatch, tmp_path)
    content = b"Time (h),Unrecognized metric\n0,0.1\n" if failure == "empty" else None
    queued = _destination_upload(client, experiment_id, unit_id, content=content)
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["job_id"]
    injected_error = RuntimeError(f"{failure} unavailable")
    if failure == "stale":
        assert client.patch(f"/api/experiments/{experiment_id}",
            headers={"Idempotency-Key": str(uuid4()), "If-Match": client.get(f"/api/experiments/{experiment_id}").headers["ETag"]},
            json={"name": "Changed"}).status_code == 200
    elif failure == "retired":
        assert _design_edit(client, experiment_id, "design-units", {"units": [{"id": unit_id, "retire": True}]}).status_code == 200
    elif failure == "revoked":
        with Session(engine) as db:
            db.get(WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)).is_active = False
            db.commit()
    elif failure == "demoted":
        with Session(engine) as db:
            membership = db.get(WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID))
            membership.role_id = db.query(Role.id).filter_by(name="viewer").scalar()
            db.commit()
    elif failure == "archived":
        with Session(engine) as db:
            db.get(Experiment, experiment_id).status = "archived"
            db.commit()
    elif failure == "capacity":
        with Session(engine) as db:
            db.add_all(Run(workspace_id=DEVELOPMENT_SANDBOX_ID, experiment_id=experiment_id,
                           name=f"Existing home {index}", status="completed") for index in range(500))
            db.commit()
    elif failure == "flag_at_commit":
        original_run = IngestionPipeline.run
        def disable_after_science(self, **kwargs):
            result = original_run(self, **kwargs)
            monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "false")
            return result
        monkeypatch.setattr(IngestionPipeline, "run", disable_after_science)
    elif failure == "flag":
        monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "false")
    elif failure == "audit":
        from app.services import experiments
        monkeypatch.setattr(experiments, "log_event", lambda *args, **kwargs: (_ for _ in ()).throw(injected_error))
    elif failure == "lease":
        monkeypatch.setattr(IngestionWorker, "_write_attempt_state", lambda *args, **kwargs: (_ for _ in ()).throw(injected_error))
    before = _counts(engine)
    with Session(engine) as db:
        run_id = db.query(IngestionUploadDestination.run_id).filter_by(job_id=job_id).scalar()
        with pytest.raises(exception_type) as refused:
            IngestionWorker(db, pipeline_cls=IngestionPipeline, heartbeat_session_factory=None).run_once()
    if failure in {"audit", "lease"}:
        assert refused.value is injected_error
    elif isinstance(refused.value, UploadDestinationError):
        assert refused.value.code == "upload_destination_unavailable"
    with Session(engine) as db:
        assert db.get(ExperimentDesignUnit, unit_id).current_run_id is None
        assert db.get(Run, run_id).experiment_id is None
        assert db.get(Run, run_id).data_revision == 0
        assert db.query(ExperimentUnitBinding).count() == 0
        assert db.query(Measurement).filter_by(run_id=run_id).count() == 0
        assert db.get(Experiment, experiment_id).status == ("archived" if failure == "archived" else "planned")
        failed_job = db.get(IngestionJob, job_id)
        assert failed_job.status != "completed"
        if failure == "empty":
            assert failed_job.error_detail["code"] == "no_columns_matched_metric_catalog"
            assert failed_job.step_details["parse"]["total_rows"] == 1
    assert _counts(engine)[1:3] == before[1:3]


def test_destination_upload_is_new_run_only_and_private(planning, monkeypatch, tmp_path):
    client, engine, _, experiment_id, unit_id = _destination_fixture(planning, monkeypatch, tmp_path)
    for data in ({"run_id": str(uuid4())}, {"force_reprocess": "true"}):
        assert _destination_upload(client, experiment_id, unit_id, **data).status_code == 422
    with Session(engine) as db:
        membership = db.get(WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID))
        membership.role_id = db.query(Role.id).filter_by(name="viewer").scalar()
        db.commit()
    assert _destination_upload(client, experiment_id, str(uuid4())).status_code == 404
    assert _destination_upload(client, experiment_id, unit_id).status_code == 403


@pytest.mark.parametrize("credential", ["revoked_session", "signed_expiry", "rotated_key"])
def test_destination_upload_rechecks_original_credential(planning, monkeypatch, tmp_path, credential):
    from app.models.domain import ExperimentDesignUnit, IngestionUploadDestination, Measurement, Run, ServicePrincipal
    from app.services.ingestion_pipeline import IngestionPipeline
    from app.services.upload_destination import UploadDestinationError
    from app.workers.ingestion import IngestionWorker

    client, engine, actor, experiment_id, unit_id = _destination_fixture(planning, monkeypatch, tmp_path)
    if credential == "rotated_key":
        service_id = uuid4()
        with Session(engine) as db:
            db.add(ServicePrincipal(id=service_id, name="Uploader", api_key_hash="f" * 64))
            db.flush()
            db.add(WorkspaceMembership(workspace_id=DEVELOPMENT_SANDBOX_ID,
                service_principal_id=service_id, role_id=db.query(Role.id).filter_by(name="technician").scalar()))
            db.commit()
        actor = Principal(id=service_id, display_name="Uploader", principal_type="service",
            roles=[], credential_type="api_key", api_key_hash="f" * 64,
            active_workspace=actor.active_workspace)
        app.dependency_overrides[require_auth] = lambda: actor
    else:
        with Session(engine) as db:
            actor.session_id = uuid4()
            db.add(UserSession(id=actor.session_id, user_id=actor.id, current_token_id=uuid4().hex))
            db.commit()
        actor.credential_type = "session"
        actor.credential_expires_at = datetime.now(timezone.utc) + timedelta(seconds=2 if credential == "signed_expiry" else 60)
    queued = _destination_upload(client, experiment_id, unit_id)
    assert queued.status_code == 202, queued.text
    if credential == "rotated_key":
        with Session(engine) as db:
            db.get(ServicePrincipal, actor.id).api_key_hash = "e" * 64
            db.commit()
    elif credential == "revoked_session":
        with Session(engine) as db:
            db.get(UserSession, actor.session_id).revoked_at = datetime.now(timezone.utc)
            db.commit()
    else:
        original_run = IngestionPipeline.run
        def expire_after_science(self, **kwargs):
            result = original_run(self, **kwargs)
            sleep(max(0, (actor.credential_expires_at - datetime.now(timezone.utc)).total_seconds()) + 0.02)
            return result
        monkeypatch.setattr(IngestionPipeline, "run", expire_after_science)
    with Session(engine) as db:
        run_id = db.query(IngestionUploadDestination.run_id).filter_by(job_id=queued.json()["job_id"]).scalar()
        with pytest.raises(UploadDestinationError):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()
    with Session(engine) as db:
        assert db.get(ExperimentDesignUnit, unit_id).current_run_id is None
        assert db.get(Run, run_id).experiment_id is None
        assert db.get(Run, run_id).data_revision == 0
        assert db.query(Measurement).filter_by(run_id=run_id).count() == 0


def test_destination_upload_intent_and_lineage_are_immutable(planning, monkeypatch, tmp_path):
    from app.models.domain import IngestionUploadDestination, Run

    client, engine, _, experiment_id, unit_id = _destination_fixture(planning, monkeypatch, tmp_path)
    queued = _destination_upload(client, experiment_id, unit_id)
    assert queued.status_code == 202, queued.text
    with Session(engine) as db:
        intent = db.query(IngestionUploadDestination).filter_by(job_id=queued.json()["job_id"]).one()
        params = {"intent": intent.id, "job": intent.job_id, "source": intent.data_source_id}
        other = Run(workspace_id=DEVELOPMENT_SANDBOX_ID, name="Another run", status="draft")
        db.add(other)
        db.flush()
        params["run"] = other.id
        db.commit()
    for statement, state in (
        ("UPDATE ingestion_upload_destinations SET expected_record_revision=999 WHERE id=:intent", "23514"),
        ("UPDATE ingestion_jobs SET step_details=step_details #- '{worker,destination_intent_id}' WHERE id=:job", "23514"),
        ("UPDATE data_sources SET run_id=:run WHERE id=:source", "23514"),
    ):
        with engine.connect() as connection:
            with pytest.raises(DBAPIError) as failure:
                connection.execute(text(statement), params)
                connection.commit()
            assert failure.value.orig.sqlstate == state
            connection.rollback()


def test_destination_upload_competing_queue_keeps_one_binding(planning, monkeypatch, tmp_path):
    from app.models.domain import ExperimentDesignUnit, ExperimentUnitBinding, IngestionUploadDestination, Measurement, Run
    from app.services.upload_destination import UploadDestinationError
    from app.workers.ingestion import IngestionWorker

    client, engine, _, experiment_id, unit_id = _destination_fixture(planning, monkeypatch, tmp_path)
    first = _destination_upload(client, experiment_id, unit_id)
    second = _destination_upload(client, experiment_id, unit_id)
    assert first.status_code == second.status_code == 202
    with Session(engine) as db:
        first_run = db.query(IngestionUploadDestination.run_id).filter_by(job_id=first.json()["job_id"]).scalar()
        second_run = db.query(IngestionUploadDestination.run_id).filter_by(job_id=second.json()["job_id"]).scalar()
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
        with pytest.raises(UploadDestinationError):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()
    with Session(engine) as db:
        assert db.get(ExperimentDesignUnit, unit_id).current_run_id == first_run
        assert db.get(Run, second_run).experiment_id is None
        assert db.query(ExperimentUnitBinding).count() == 1
        assert db.query(Measurement).filter_by(run_id=first_run).count() == 2
        assert db.query(Measurement).filter_by(run_id=second_run).count() == 0


@pytest.mark.parametrize("mismatch", ["principal_id", "result_id", "operation"])
def test_destination_upload_receipt_identity_guard(planning, monkeypatch, tmp_path, mismatch):
    from app.models.domain import IngestionUploadDestination

    client, engine, _, experiment_id, unit_id = _destination_fixture(planning, monkeypatch, tmp_path)
    queued = _destination_upload(client, experiment_id, unit_id)
    assert queued.status_code == 202, queued.text
    with Session(engine) as db:
        original = db.query(IngestionUploadDestination).filter_by(job_id=queued.json()["job_id"]).one()
        receipt = db.get(CommandReceipt, original.receipt_id)
        intent_values = {column.name: getattr(original, column.name) for column in original.__table__.columns}
        receipt_values = {column.name: getattr(receipt, column.name) for column in receipt.__table__.columns}
        receipt_values.update(id=uuid4(), idempotency_key=str(uuid4()))
        receipt_values[mismatch] = "experiments.bind" if mismatch == "operation" else uuid4()
        intent_values["receipt_id"] = receipt_values["id"]
        db.execute(IngestionUploadDestination.__table__.delete().where(IngestionUploadDestination.id == original.id))
        db.execute(CommandReceipt.__table__.insert().values(**receipt_values))
        db.execute(IngestionUploadDestination.__table__.insert().values(**intent_values))
        with pytest.raises(DBAPIError) as failure:
            db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        assert failure.value.orig.sqlstate == "23514"
        assert "initiating receipt" in str(failure.value.orig)
        db.rollback()


@pytest.mark.parametrize("outcome", ["published", "exhausted", "bookkeeping_failed"])
def test_destination_upload_accounts_retained_volume(planning, monkeypatch, tmp_path, outcome):
    from app.api.endpoints import upload
    from app.models.domain import RetainedStorageCapacity, ScientificStorageReservation, UploadedFile

    client, engine, _, experiment_id, unit_id = _destination_fixture(planning, monkeypatch, tmp_path)
    with Session(engine) as db:
        db.add(RetainedStorageCapacity(id=1, volume_device=tmp_path.stat().st_dev,
            minimum_free_bytes=(2**62 if outcome == "exhausted" else 0), measurement_digest="a" * 64))
        db.commit()
    if outcome == "bookkeeping_failed":
        def fail_accounting(*args, **kwargs):
            raise RuntimeError("accounting unavailable")
        monkeypatch.setattr(upload, "finish_retained_upload", fail_accounting)
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    queued = _destination_upload(client, experiment_id, unit_id, key="capacity-upload", etag=etag)
    if outcome == "exhausted":
        assert queued.status_code == 409, queued.text
        assert queued.json()["detail"]["code"] == "retained_capacity_exhausted"
        assert not list(tmp_path.iterdir())
    else:
        assert queued.status_code == 202, queued.text
        with Session(engine) as db:
            uploaded = db.query(UploadedFile).one()
            assert (tmp_path / uploaded.file_path).read_bytes() == b"Time (h),OD 600\n0,0.1\n1,0.2\n"
        if outcome == "published":
            replay = _destination_upload(client, experiment_id, unit_id, key="capacity-upload", etag=etag)
            assert replay.status_code == 202 and replay.json() == queued.json()
    with Session(engine) as db:
        reservations = db.query(ScientificStorageReservation).order_by(ScientificStorageReservation.created_at).all()
        if outcome == "published":
            assert [row.state for row in reservations] == ["published", "abandoned"]
            assert db.get(RetainedStorageCapacity, 1).reserved_bytes == 0
        elif outcome == "exhausted":
            assert reservations == []
        else:
            assert [row.state for row in reservations] == ["active"]
            assert db.get(RetainedStorageCapacity, 1).reserved_bytes == upload.MAX_FILE_SIZE


def test_destination_upload_source_lock_precedes_run(planning, monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app.models.domain import DataSource, IngestionUploadDestination, Run
    from app.workers.ingestion import IngestionWorker

    client, engine, _, experiment_id, unit_id = _destination_fixture(planning, monkeypatch, tmp_path)
    queued = _destination_upload(client, experiment_id, unit_id)
    assert queued.status_code == 202, queued.text
    with Session(engine) as db:
        intent = db.query(IngestionUploadDestination).filter_by(job_id=queued.json()["job_id"]).one()
        source_id, run_id = intent.data_source_id, intent.run_id
    source_wait = Event()

    def detect_source_lock(connection, cursor, statement, parameters, context, many):
        if "FROM data_sources" in statement and "FOR UPDATE" in statement:
            source_wait.set()

    def execute_worker():
        with Session(engine) as db:
            return IngestionWorker(db, heartbeat_session_factory=None).run_once()

    with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as writer:
        writer.query(DataSource).filter_by(id=source_id).with_for_update().one()
        event.listen(engine, "before_cursor_execute", detect_source_lock)
        try:
            future = pool.submit(execute_worker)
            assert source_wait.wait(5)
            writer.query(Run).filter_by(id=run_id).with_for_update(nowait=True).one()
            assert not future.done()
            writer.commit()
            assert future.result(timeout=10) is not None
        finally:
            event.remove(engine, "before_cursor_execute", detect_source_lock)


def test_completion_pin_upgrade_preserves_populated_unavailable_snapshot(planning, guarded_database):
    import subprocess
    import sys
    from pathlib import Path

    client, engine, _ = planning
    experiment_id = _create(client).json()["result"]["id"]
    run_id = _execution_rows(engine)[0]
    assert _binding_command(client, experiment_id, {"bindings": [{"run_id": run_id,
        "unit": {"sample_role": "control"}}]}).status_code == 200
    completed = _transition(client, experiment_id, {"action": "complete", "conclusion": "Retained R1",
        "acknowledge_incomplete": True, "reason": "Responses unavailable"})
    assert completed.status_code == 200, completed.text
    with engine.connect() as connection:
        before = connection.execute(text("""
            SELECT id, workspace_id, experiment_id, record_revision, context_revision,
                   context_snapshot, response_manifest, digest
            FROM experiment_completion_snapshots
        """)).one()

    def alembic(*arguments):
        result = subprocess.run([sys.executable, "-m", "alembic", *arguments],
            cwd=Path(__file__).resolve().parents[1], env=guarded_database.child_environment(),
            capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stdout + result.stderr

    alembic("downgrade", "storage_ops_20260905_01")
    alembic("upgrade", "head")
    alembic("check")
    with engine.connect() as connection:
        after = connection.execute(text("""
            SELECT id, workspace_id, experiment_id, record_revision, context_revision,
                   context_snapshot, response_manifest, digest
            FROM experiment_completion_snapshots
        """)).one()
        assert after == before
        assert connection.execute(text("SELECT publishing_transaction_id FROM experiment_completion_snapshots")).scalar_one() is None
        assert connection.execute(text("SELECT count(*) FROM experiment_completion_scalar_pins")).scalar_one() == 0
