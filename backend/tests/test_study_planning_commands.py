"""Study commands, design, binding and membership contracts."""

from datetime import datetime, timedelta, timezone
from time import monotonic
from uuid import uuid4

import pytest
from fastapi import Request
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
    WORKSPACE_ADMIN_USER_ID,
    membership_id,
)
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    CommandReceiptExperiment,
    ConditionAssignment,
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    ExperimentUnitBinding,
    FactorDefinitionVersion,
    Role,
    Run,
    RunEvent,
    ServicePrincipal,
    User,
    UserSession,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.experiments import ExperimentCreate
from app.services.command_receipts import CommandBusyError, CommandRequest
from app.services.experiments import create_experiment
from scripts.synth_data.demo_reset import reset_workspace
from tests.factories.users import lapse_family, outlive_family, revoke_family
from tests.planning_fixtures import (
    _binding_command,
    _counts,
    _create,
    _design_edit,
    _design_seed,
    _duplicate_command,
    _execution_rows,
    _move_request,
    _planning_role,
    _unassign_command,
)
from tests.planning_fixtures import (
    planning as planning,
)

pytestmark = pytest.mark.integration

_REQUEST = Request({"type": "http", "headers": [], "client": None})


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
        links = [
            (str(row.id), db.get(AuditLog, row.audit_log_id).after_json["change_id"])
            for row in db.query(ExperimentChange)
        ]
    assert len(links) == 2
    assert all(change_id == audited for change_id, audited in links)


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


def test_visible_insufficient_permission_is_403(planning, api_client):
    client, engine, actor = planning
    actor.active_workspace.role = "viewer"
    api_client(authorization=actor, client=client)
    response = _create(client)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "workspace_permission_denied"
    assert _counts(engine) == (0, 0, 0, 0)


def test_inactive_owner_is_retained_but_cannot_be_assigned(planning, api_client):
    client, engine, _ = planning
    owner_id = membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
    first = _create(client, owner_membership_id=str(owner_id))
    assert first.status_code == 201, first.text
    with Session(engine) as db:
        owner = db.get(WorkspaceMembership, owner_id)
        owner.is_active = False
        db.commit()
    # Another live reader is needed after revoking the authoring membership.

    actor = Principal(
        id=WORKSPACE_ADMIN_USER_ID, display_name="Admin", principal_type="user", roles=["admin"]
    )
    api_client(principal=actor, client=client)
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


def _sign_in(engine, actor, lifetime: timedelta):
    session_id = uuid4()
    with Session(engine) as db:
        db.add(UserSession(id=session_id, user_id=actor.id, current_token_id=uuid4().hex))
        db.commit()
    actor.credential_type = "session"
    actor.session_id = session_id
    actor.credential_expires_at = datetime.now(timezone.utc) + lifetime
    return session_id


def _create_in_command(db, actor, key: str, handler) -> None:
    command = CommandRequest(
        operation="experiment.create",
        idempotency_key=key,
        path={},
        body=ExperimentCreate(name="Study", experiment_type="other").model_dump(mode="json"),
    )
    outcome = run_scoped_command(
        _REQUEST,
        db,
        actor,
        command,
        handler=handler,
        check_visibility=lambda: None,
        minimum_role="scientist",
        capability="planning",
    )
    assert outcome.receipt.status_code == 201


@pytest.mark.parametrize(
    "revocation",
    ["workspace", "user", "membership", "role", "session", "lapsed", "missing_session"],
)
def test_live_authority_rejects_stale_dependency_on_replay(planning, revocation, api_client):
    client, engine, actor = planning
    session_id = _sign_in(engine, actor, timedelta(minutes=10))
    first = _create(client)
    assert first.status_code == 201, first.text
    api_client(authorization=actor, client=client)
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
            revoke_family(db, session_id)
        elif revocation == "lapsed":
            lapse_family(db, session_id)
        else:
            actor.session_id = None
        db.commit()
    response = _create(client)
    expected = (
        404 if revocation in {"workspace", "membership"} else 403 if revocation == "role" else 401
    )
    assert response.status_code == expected, response.text
    assert _counts(engine) == (1, 1, 1, 1)


def _signed_in_since(engine, actor, beyond: timedelta) -> None:
    session_id = _sign_in(engine, actor, timedelta(minutes=10))
    with Session(engine) as db:
        outlive_family(db, session_id, beyond=beyond)
        db.commit()


def test_a_session_past_its_lifetime_cannot_command(planning):
    client, engine, actor = planning
    _signed_in_since(engine, actor, timedelta(minutes=1))

    response = _create(client)

    assert (response.status_code, response.json()["detail"]["code"]) == (401, "credential_revoked")
    assert _counts(engine) == (0, 0, 0, 0)


def test_a_session_just_inside_its_lifetime_commands(planning):
    client, engine, actor = planning
    _signed_in_since(engine, actor, -timedelta(minutes=1))

    assert _create(client).status_code == 201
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


def test_ingestion_audit_lock_returns_bounded_busy_and_same_key_retry(
    planning, guarded_database, monkeypatch
):
    client, engine, _ = planning
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with monkeypatch.context() as budget, owner.connect() as blocker:
            budget.setenv("COMMAND_LOCK_TIMEOUT_MS", "150")
            budget.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "1000")
            blocker.execute(text("LOCK TABLE audit_logs IN SHARE MODE"))
            busy = _create(client)
            assert busy.status_code == 409, busy.text
            assert busy.json()["detail"]["code"] == "command_busy"
            assert busy.headers["Retry-After"] == "1"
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

    client, engine, actor = planning
    command = CommandRequest(
        operation="experiment.create",
        idempotency_key="planning-create-01",
        path={},
        body=ExperimentCreate(name="pH screen", experiment_type="optimization").model_dump(
            mode="json"
        ),
    )
    with monkeypatch.context() as budget, Session(engine) as db:
        budget.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "300")

        def slow_handler(context):
            result = create_experiment(db, context)
            db.execute(text("SELECT pg_sleep(0.2)"))
            db.execute(text("SELECT pg_sleep(0.2)"))
            return result

        with pytest.raises(CommandBusyError):
            run_scoped_command(
                _REQUEST,
                db,
                actor,
                command,
                handler=slow_handler,
                check_visibility=lambda: None,
                minimum_role="scientist",
                capability="planning",
            )
        assert db.execute(text("SHOW statement_timeout")).scalar_one() == "0"
        db.rollback()
    assert _counts(engine) == (0, 0, 0, 0)
    retry = _create(client)
    assert retry.status_code == 201, retry.text


def test_command_budget_expiry_at_commit_rolls_back_staged_receipt(planning, monkeypatch):
    client, engine, _ = planning
    spent = 0.0

    def budget_clock():
        return monotonic() + spent

    def spend_the_budget(session):
        nonlocal spent
        if not session.in_nested_transaction():
            spent = 3600.0

    monkeypatch.setattr("app.db.transaction_budget.monotonic", budget_clock)
    event.listen(Session, "before_commit", spend_the_budget)
    try:
        refused = _create(client)
    finally:
        event.remove(Session, "before_commit", spend_the_budget)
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


def test_service_key_rotation_revokes_command_replay(planning, api_client):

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
    api_client(principal=actor, client=client)
    first = _create(client)
    assert first.status_code == 201, first.text
    with Session(engine) as db:
        db.get(ServicePrincipal, service_id).api_key_hash = "b" * 64
        db.commit()
    api_client(authorization=actor, client=client)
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
        (
            "UPDATE user_sessions SET revoked_at = clock_timestamp(), revoked_reason = 'logout' "
            "WHERE id = :session"
        ),
    ],
)
def test_live_authority_locks_prevent_revocation_during_publication(planning, revocation):

    _, engine, actor = planning
    session_id = _sign_in(engine, actor, timedelta(minutes=1))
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

        _create_in_command(db, actor, "authority-lock-01", handler)
    assert _counts(engine) == (1, 1, 1, 1)


def test_access_expiring_during_command_publishes_while_the_session_lives(planning):

    _, engine, actor = planning
    _sign_in(engine, actor, timedelta(milliseconds=150))
    with Session(engine) as db:

        def handler(context):
            result = create_experiment(db, context)
            db.execute(text("SELECT pg_sleep(0.2)"))
            return result

        _create_in_command(db, actor, "expiry-during-01", handler)
    assert _counts(engine) == (1, 1, 1, 1)


def test_guarded_workspace_reset_removes_planning_children_and_keeps_audit(planning, tmp_path):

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
        parents = (
            db.query(Experiment)
            .filter(Experiment.id.in_([experiment_id, other_id]))
            .order_by(Experiment.id)
            .all()
        )
        db.add(
            CommandReceipt(
                id=group_id,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                principal_id=DEVELOPER_USER_ID,
                principal_type="user",
                operation="experiment.runs.move",
                idempotency_key="reset-multi-parent",
                request_hash="0" * 64,
                status_code=200,
                result_kind="experiment_move",
                result_id=group_id,
                result_experiment_ids=[parent.id for parent in parents],
            )
        )
        db.add_all(
            CommandReceiptExperiment(
                receipt_id=group_id,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                experiment_id=parent.id,
                record_revision=parent.record_revision,
                context_revision=parent.context_revision,
            )
            for parent in parents
        )
        db.commit()
        with pytest.raises(IntegrityError):
            db.execute(
                text(
                    "UPDATE command_receipt_experiments SET record_revision=record_revision+1 WHERE receipt_id=:id"
                ),
                {"id": group_id},
            )
        db.rollback()
        db.execute(text("DELETE FROM experiments WHERE id=:id"), {"id": experiment_id})
        db.commit()
        retained = db.get(CommandReceipt, group_id)
        assert len(retained.result_experiment_ids) == 2
        assert (
            db.query(CommandReceiptExperiment)
            .filter(CommandReceiptExperiment.receipt_id == group_id)
            .count()
            == 1
        )
        db.execute(text("DELETE FROM experiments WHERE id=:id"), {"id": other_id})
        with pytest.raises(IntegrityError):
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


def test_owner_discovery_is_bounded_workspace_local_and_active_scientists_only(planning):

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
        for role in ("viewer", "technician"):
            user_id = uuid4()
            db.add(User(id=user_id, display_name=role, email=f"{user_id}@example.test"))
            db.flush()
            db.add(
                WorkspaceMembership(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    user_id=user_id,
                    role_id=db.query(Role.id).filter(Role.name == role).scalar(),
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
    assert all(row["is_active"] is True for row in options)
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


def test_design_versions_pin_conditions_and_keep_recorded_history(planning):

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
        f"/api/experiments/{other}/design-units",
        params=[("unit_ids", unit["id"]) for unit in units],
    )
    assert foreign_batch.json()["total"] == 0 and foreign_batch.json()["units"] == []
    assert (
        _design_edit(
            client,
            experiment_id,
            "design-units",
            {"units": [{"id": units[1]["id"], "retire": True}]},
        ).status_code
        == 200
    )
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


def test_reference_intervals_preserve_homes_and_archived_evidence(planning):

    client, engine, _ = planning
    experiment_id = _create(client).json()["result"]["id"]
    run_id = _execution_rows(engine, statuses=("archived",))[0]
    path = f"/api/experiments/{experiment_id}/reference-runs"
    body = {"run_id": run_id, "label": "Historical benchmark", "position": 1}

    def add():
        return client.post(
            path,
            json=body,
            headers={
                "Idempotency-Key": str(uuid4()),
                "If-Match": client.get(f"/api/experiments/{experiment_id}").headers["ETag"],
            },
        )

    assert add().status_code == 200
    first = client.get(path).json()["references"][0]
    assert first["historical"] is True
    assert client.get(f"/api/experiments/{experiment_id}").json()["status"] == "planned"
    assert add().json()["result"]["record_revision"] == "2"
    removed = client.post(
        f"{path}/{run_id}/remove",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": client.get(f"/api/experiments/{experiment_id}").headers["ETag"],
        },
    )
    assert removed.status_code == 200, removed.text
    assert client.get(path).json()["total"] == 0
    assert add().status_code == 200
    assert client.get(path).json()["references"][0]["id"] != first["id"]
    assert client.get(path, params={"include_removed": True}).json()["total"] == 2
    with Session(engine) as db:
        run = db.query(Run).filter(Run.id == run_id).one()
        assert run.experiment_id is None and run.data_revision == 7


def test_binding_activation_replay_unassign_and_rebind_preserve_execution_and_plan(planning):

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


def test_move_atomic_swap_retains_source_plan_history_and_grouped_replay(planning):

    client, engine, _ = planning
    parents = [_create(client, key=str(uuid4())).json()["result"]["id"] for _ in range(2)]
    runs = _execution_rows(engine, statuses=("completed", "completed"))
    units = []
    for index, parent in enumerate(parents):
        bound = _binding_command(
            client,
            parent,
            {
                "bindings": [
                    {
                        "run_id": runs[index],
                        "unit": {"sample_role": "control", "label": f"Slot {index}"},
                    }
                ]
            },
        )
        assert bound.status_code == 200, bound.text
        units.append(client.get(f"/api/experiments/{parent}/design-units").json()["units"][0]["id"])
    before_counts = _counts(engine)
    moved, body = _move_request(
        client,
        [
            {
                "run_id": runs[index],
                "expected_home_experiment_id": parents[index],
                "experiment_id": parents[1 - index],
                "unit_id": units[1 - index],
            }
            for index in range(2)
        ],
        key="swap-two-parents",
    )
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
        assert (
            db.query(ExperimentUnitBinding)
            .filter(ExperimentUnitBinding.unbound_at.is_(None))
            .count()
            == 2
        )
        assert (
            db.query(CommandReceiptExperiment)
            .filter(CommandReceiptExperiment.receipt_id == moved.json()["receipt_id"])
            .count()
            == 2
        )
    replay = client.post(
        "/api/experiments/move-runs", json=body, headers={"Idempotency-Key": "swap-two-parents"}
    )
    assert replay.status_code == 200 and replay.json() == moved.json(), replay.text
    assert replay.headers["Command-Replayed"] == "true"
    noop, _ = _move_request(
        client,
        [
            {
                "run_id": runs[index],
                "expected_home_experiment_id": parents[1 - index],
                "experiment_id": parents[1 - index],
                "unit_id": units[1 - index],
            }
            for index in range(2)
        ],
    )
    assert noop.status_code == 200, noop.text
    assert noop.json()["result"]["experiments"] == refs


def test_a_binding_or_a_move_that_names_a_new_unit_is_refused_without_a_key(planning):

    client, engine, _ = planning
    source = _create(client, key=str(uuid4())).json()["result"]["id"]
    destination = _create(client, key=str(uuid4())).json()["result"]["id"]
    (run_id,) = _execution_rows(engine, experiment_id=source)
    unit = {"sample_role": "treatment"}
    revisions = {
        parent: client.get(f"/api/experiments/{parent}").json()["record_revision"]
        for parent in (source, destination)
    }
    etag = client.get(f"/api/experiments/{source}").headers["ETag"]
    counts = _counts(engine)

    bound = client.post(
        f"/api/experiments/{source}/runs",
        json={"bindings": [{"run_id": run_id, "unit": unit}]},
        headers={"If-Match": etag},
    )
    moved = client.post(
        "/api/experiments/move-runs",
        json={
            "reason": "Correction",
            "expected_revisions": revisions,
            "moves": [
                {
                    "run_id": run_id,
                    "expected_home_experiment_id": source,
                    "experiment_id": destination,
                    "unit": unit,
                }
            ],
        },
    )

    for response in (bound, moved):
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "idempotency_key_required"
    assert _counts(engine) == counts
    with Session(engine) as db:
        units = db.query(ExperimentDesignUnit).filter(
            ExperimentDesignUnit.experiment_id.in_([source, destination])
        )
        assert units.count() == 0


def test_move_preconditions_rollback_privacy_and_live_replay(planning):

    client, engine, actor = planning
    source = _create(client, key=str(uuid4())).json()["result"]["id"]
    destination = _create(client, key=str(uuid4())).json()["result"]["id"]
    runs = _execution_rows(engine, statuses=("completed", "running"), experiment_id=source)
    moves = [
        {
            "run_id": run,
            "expected_home_experiment_id": source,
            "experiment_id": destination,
            "unit": {"sample_role": "treatment"},
        }
        for run in runs
    ]
    for revisions, status in [({}, 422), ({source: "0", destination: "0"}, 412)]:
        response, _ = _move_request(client, moves, revisions=revisions)
        assert response.status_code == status, response.text
    missing = client.post(
        "/api/experiments/move-runs",
        json={"reason": "Correction", "moves": moves},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert missing.status_code == 428, missing.text
    counts = _counts(engine)
    rejected, _ = _move_request(client, moves)
    assert rejected.status_code == 409, rejected.text
    assert _counts(engine) == counts
    with Session(engine) as db:
        assert all(str(db.get(Run, run_id).experiment_id) == source for run_id in runs)
    moved, body = _move_request(client, moves[:1], key="move-live-replay")
    assert moved.status_code == 200, moved.text
    wrong_home = [{**moves[0], "expected_home_experiment_id": source}]
    conflict, _ = _move_request(client, wrong_home)
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "run_home_changed"
    _planning_role(engine, actor, "viewer")
    denied = client.post(
        "/api/experiments/move-runs", json=body, headers={"Idempotency-Key": "move-live-replay"}
    )
    assert denied.status_code == 403
    hidden = [{**moves[0], "experiment_id": str(uuid4())}]
    response, _ = _move_request(client, hidden, revisions={source: "1"})
    assert response.status_code == 404
    _planning_role(engine, actor, "scientist")
    with Session(engine) as db:
        db.delete(db.get(Experiment, source))
        db.commit()
    gone = client.post(
        "/api/experiments/move-runs", json=body, headers={"Idempotency-Key": "move-live-replay"}
    )
    assert gone.status_code == 404


def test_move_reference_removal_requires_acknowledgment_and_retains_evidence(planning):

    client, engine, _ = planning
    source = _create(client, key=str(uuid4())).json()["result"]["id"]
    destination = _create(client, key=str(uuid4())).json()["result"]["id"]
    run = _execution_rows(engine, experiment_id=source)[0]
    etag = client.get(f"/api/experiments/{destination}").headers["ETag"]
    reference = client.post(
        f"/api/experiments/{destination}/reference-runs",
        json={"run_id": run, "label": "Comparator", "position": 1},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
    )
    assert reference.status_code == 200, reference.text
    move = {
        "run_id": run,
        "expected_home_experiment_id": source,
        "experiment_id": destination,
        "unit": {"sample_role": "blank"},
    }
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


def test_disabled_planning_refuses_new_commands_and_receipt_replay_but_keeps_reads(
    planning, monkeypatch
):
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


def test_duplicate_selected_planned_values_pin_fresh_versions_without_execution_evidence(planning):

    client, engine, _ = planning
    source, factors, units = _design_seed(client)
    assigned = _design_edit(
        client,
        source,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": units[0]["id"],
                    "factor_id": factors[0]["id"],
                    "kind": "planned",
                    "value_numeric": "7.20",
                },
                {
                    "unit_id": units[0]["id"],
                    "factor_id": factors[0]["id"],
                    "kind": "recorded",
                    "value_numeric": "7.10",
                    "provenance": "Logbook",
                },
            ]
        },
    )
    assert assigned.status_code == 200, assigned.text
    renamed = _design_edit(
        client,
        source,
        "factors",
        {"factors": [{"id": factors[0]["id"], "name": "Current pH name"}]},
    )
    assert renamed.status_code == 200, renamed.text
    run_id = _execution_rows(engine)[0]
    bound = _binding_command(
        client, source, {"bindings": [{"run_id": run_id, "unit_id": units[0]["id"]}]}
    )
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
        conditions = (
            db.query(ConditionAssignment)
            .filter(ConditionAssignment.experiment_id == destination)
            .all()
        )
        assert len(conditions) == 1 and conditions[0].kind == "planned"
        assert str(conditions[0].value_numeric) == "7.20"
        pinned = db.get(FactorDefinitionVersion, conditions[0].factor_version_id)
        assert pinned.name == "pH"
        latest = (
            db.query(FactorDefinitionVersion)
            .filter(FactorDefinitionVersion.factor_id == pinned.factor_id)
            .order_by(FactorDefinitionVersion.version.desc())
            .first()
        )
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
    reference = client.post(
        f"/api/experiments/{source}/reference-runs",
        json={"run_id": run, "label": "Baseline", "position": 1},
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": client.get(f"/api/experiments/{source}").headers["ETag"],
        },
    )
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
    retired = _design_edit(
        client, source, "design-units", {"units": [{"id": units[0]["id"], "retire": True}]}
    )
    assert retired.status_code == 200
    assert (
        _duplicate_command(
            client, source, {"name": "Retired", "unit_ids": [units[0]["id"]]}
        ).status_code
        == 409
    )


def test_duplicate_legacy_selection_requires_explicit_type_and_sample_roles(planning):

    client, engine, _ = planning
    source = _create(client).json()["result"]["id"]
    identifiers = [uuid4() for _ in range(501)]
    with Session(engine) as db:
        db.get(Experiment, source).experiment_type = "unknown"
        db.add_all(
            [
                ExperimentDesignUnit(
                    id=identifier,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    experiment_id=source,
                    position=index + 1,
                    sample_role="unclassified",
                )
                for index, identifier in enumerate(identifiers)
            ]
        )
        db.commit()
    missing_type = _duplicate_command(client, source, {"name": "Follow-up"})
    assert missing_type.status_code == 422, missing_type.text
    whole = _duplicate_command(client, source, {"name": "Follow-up", "experiment_type": "other"})
    assert whole.status_code == 409, whole.text
    body = {"name": "Follow-up", "experiment_type": "other", "unit_ids": [str(identifiers[0])]}
    assert _duplicate_command(client, source, body).status_code == 422
    classified = _duplicate_command(
        client, source, {**body, "sample_role_overrides": {str(identifiers[0]): "control"}}
    )
    assert classified.status_code == 201, classified.text
    copied = client.get(
        f"/api/experiments/{classified.json()['result']['id']}/design-units"
    ).json()["units"]
    assert len(copied) == 1 and copied[0]["sample_role"] == "control"
    assert (
        _duplicate_command(
            client, source, {**body, "sample_role_overrides": {str(identifiers[1]): "control"}}
        ).status_code
        == 422
    )
    assert (
        _duplicate_command(
            client, source, {**body, "sample_role_overrides": {str(uuid4()): "control"}}
        ).status_code
        == 404
    )
