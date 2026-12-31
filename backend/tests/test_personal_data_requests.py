"""Run the operator's personal data SQL against a real account and audit trail."""

from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy.engine import make_url

from app.db.database import SessionLocal
from app.models.runs import Run
from tests.factories.access_requests import APPROVE, commit_access_request, commit_workspace
from tests.factories.access_requests import admin as admin
from tests.factories.access_requests import admin_client as admin_client
from tests.factories.access_requests import mail as mail
from tests.factories.credentials import RECOVERY, REPLACEMENT, recovery_token
from tests.factories.users import (
    MEMBER_PASSWORD,
    commit_membership,
    session_authorization,
    user_path,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "ops"
EMAIL = "privacy-subject@example.test"
IP = "192.0.2.83"
BROWSER = "Privacy Subject Browser"
DISPLAY_NAME = "Ada Lovelace"
WORKSPACE_NAME = "Ada Lovelace's Lab"
WORKSPACE_SLUG = "ada-lovelace-s-lab"


@pytest.fixture
def owner_db(guarded_database):
    owner_uri = (
        make_url(guarded_database.migration_database_url)
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )
    with psycopg.connect(owner_uri, autocommit=True) as db:
        yield db


def _run_sql(db, script: str, email: str):
    with db.transaction():
        db.execute("SELECT set_config('fermplot.privacy_email', %s, true)", (f" {email.upper()} ",))
        db.execute((SCRIPTS / "personal-data-subject.sql").read_text())
        result = db.execute((SCRIPTS / script).read_text())
        if script == "export-personal-data.sql":
            return result.fetchone()[0]
        matches = [(source, str(row_id), address) for source, row_id, address in result.fetchall()]
        assert result.nextset()
        return matches, dict(result.fetchall())


def _study(client, headers):
    response = client.post(
        "/api/experiments",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={"name": "Feed screen", "experiment_type": "optimization"},
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _credential(client, headers, *, run_id=None):
    scope = (
        {"resource_mode": "runs", "run_ids": [run_id], "scopes": ["data:read"]}
        if run_id
        else {"resource_mode": "workspace", "scopes": ["experiments:read", "experiments:draft"]}
    )
    response = client.post(
        "/api/api-tokens",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={
            "name": EMAIL,
            "role_ceiling": "scientist",
            **scope,
        },
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    return payload["credential"]["id"], payload["secret"]


def _remaining_personal_values(db):
    tables = db.execute(
        """
        SELECT relname FROM pg_class
        WHERE relnamespace = 'public'::regnamespace
          AND relkind IN ('r', 'p') AND NOT relispartition
        """
    ).fetchall()
    return [
        (table, field, value)
        for (table,) in tables
        for field, value in db.execute(
            sql.SQL(
                """
                SELECT field.key, field.value FROM public.{} AS row,
                    jsonb_each_text(to_jsonb(row) - %s::text[]) AS field,
                    unnest(%s::text[]) AS personal(value)
                WHERE strpos(lower(field.value), lower(personal.value)) > 0
                LIMIT 1
                """
            ).format(sql.Identifier(table)),
            (
                ["actor"] if table == "audit_logs" else [],
                [EMAIL, IP, BROWSER, DISPLAY_NAME, WORKSPACE_NAME, WORKSPACE_SLUG],
            ),
        ).fetchall()
    ]


def test_export_and_delete_one_person(owner_db, api_client, admin, mail, monkeypatch):
    monkeypatch.setenv("FEATURE_AGENT_ACCESS_ENABLED", "true")
    client = api_client(lifespan=False, base_url="https://app.example")
    operator_client = api_client(lifespan=False, base_url="https://app.example")
    request_id = commit_access_request(email=EMAIL, organization=None)
    operator = {"Authorization": session_authorization(admin.id)}
    approval = operator_client.post(
        APPROVE.format(request_id),
        headers=operator,
        json={"grant_demo_workspace": False, "platform_admin": True},
    )
    assert approval.status_code == 200, approval.text
    approved = approval.json()
    user_id = approved["user"]["id"]
    workspace_id = approved["user"]["memberships"][0]["workspace_id"]
    assert approved["user"]["memberships"][0]["workspace_name"] == WORKSPACE_NAME
    assert approved["user"]["memberships"][0]["workspace_slug"] == WORKSPACE_SLUG
    person = {"X-Real-IP": IP, "User-Agent": BROWSER}

    invite = client.post(
        RECOVERY["invite"].path,
        json={
            "token": approved["invite_url"].split("token=", 1)[1],
            "password": MEMBER_PASSWORD,
        },
        headers=person,
    )
    assert invite.status_code == 200, invite.text
    reset = client.post(
        RECOVERY["password_reset"].path,
        json={"token": recovery_token("password_reset", user_id), "password": REPLACEMENT},
        headers=person,
    )
    assert reset.status_code == 200, reset.text
    renamed = operator_client.patch(
        user_path(user_id), headers=operator, json={"display_name": "Renamed"}
    )
    assert renamed.status_code == 200, renamed.text

    workspace = {"X-Workspace-ID": workspace_id}
    unused_id, _ = _credential(client, workspace | person)
    used_id, secret = _credential(client, workspace | person)
    with SessionLocal() as session:
        run = Run(
            workspace_id=UUID(workspace_id),
            name="Granted run",
            status="completed",
            timezone="UTC",
        )
        session.add(run)
        session.commit()
        run_id = str(run.id)
    fixed_id, _ = _credential(client, workspace | person, run_id=run_id)
    study = _study(operator_client, workspace | person | {"Authorization": f"Bearer {secret}"})
    commit_membership(admin.id, workspace_id, "admin")
    other = _study(
        operator_client,
        workspace | operator | {"X-Real-IP": "192.0.2.84", "User-Agent": "Other Browser"},
    )

    db = owner_db
    db.execute(
        "INSERT INTO oidc_identities (user_id, issuer, subject) VALUES (%s, %s, %s)",
        (user_id, "https://issuer.example", "member"),
    )
    # A fixed-run grant normally reads only. A retained receipt exercises the run cleanup
    # independently of the foreign key cascade that deletes grants for unused credentials.
    db.execute(
        """
        INSERT INTO command_receipts (
            workspace_id, principal_id, principal_type, operation, idempotency_key,
            request_hash, status_code, result_kind, result_id, delegated_credential_id
        ) VALUES (%s, %s, 'user', 'run.read', 'retained-run-read', repeat('0', 64), 200, 'run', %s, %s)
        """,
        (workspace_id, user_id, run_id, fixed_id),
    )
    legacy_request = str(uuid4())
    db.execute(
        """
        INSERT INTO audit_logs (
            actor, action, target_type, target_id, ip_address, user_agent, before_json, after_json
        ) VALUES ('Former reviewer', 'review', 'access_request', %s, %s, %s, %s, %s)
        """,
        (
            legacy_request,
            IP,
            BROWSER,
            Jsonb(
                {
                    "email": EMAIL,
                    "display_name": "Former Name",
                    "workspace_name": "Member workspace",
                    "workspace_slug": WORKSPACE_SLUG,
                    "status": "pending",
                }
            ),
            Jsonb(
                {
                    "email": EMAIL,
                    "workspace_name": WORKSPACE_NAME,
                    "workspace_slug": "member-workspace",
                    "slug": WORKSPACE_SLUG,
                    "status": "declined",
                }
            ),
        ),
    )

    exported = _run_sql(db, "export-personal-data.sql", EMAIL)
    assert [user["email"] for user in exported["users"]] == [EMAIL]
    assert [request["id"] for request in exported["access_requests"]] == [str(request_id)]
    assert [item["workspace_id"] for item in exported["workspace_memberships"]] == [workspace_id]
    assert exported["workspaces"] == [
        {"id": workspace_id, "name": WORKSPACE_NAME, "slug": WORKSPACE_SLUG}
    ]
    assert exported["oidc_identities"] == [
        {"user_id": user_id, "issuer": "https://issuer.example", "subject": "member"}
    ]
    assert [item["user_id"] for item in exported["user_roles"]] == [user_id]
    assert {item["id"] for item in exported["delegated_credentials"]} == {
        unused_id,
        used_id,
        fixed_id,
    }
    assert {item["credential_id"] for item in exported["delegated_credential_scopes"]} == {
        unused_id,
        used_id,
        fixed_id,
    }
    assert [item["credential_id"] for item in exported["delegated_credential_runs"]] == [fixed_id]
    assert [item["credential_id"] for item in exported["delegated_credential_usage"]] == [used_id]
    assert {
        (session["ip_address"], session["user_agent"]) for session in exported["user_sessions"]
    } == {(IP, BROWSER)}
    audit = exported["audit_logs"]
    targets = {row["target_id"] for row in audit}
    assert {study, legacy_request, str(request_id), user_id} <= targets
    assert other not in targets
    assert {(row["ip_address"], row["user_agent"]) for row in audit if row["workspace_id"]} == {
        (IP, BROWSER)
    }
    assert {"invite_issued", "invite_accepted", "password_reset"} <= {
        (row["after_json"] or {}).get("event") for row in audit
    }

    identities, counts = _run_sql(db, "delete-personal-data.sql", EMAIL)

    assert identities == [("users", user_id, EMAIL), ("access_requests", str(request_id), EMAIL)]
    assert counts == {table: len(rows) for table, rows in exported.items()}
    assert _remaining_personal_values(db) == []
    credentials = [unused_id, used_id, fixed_id]
    for table, key, ids in (
        ("user_roles", "user_id", [user_id]),
        ("oidc_identities", "user_id", [user_id]),
        ("user_sessions", "user_id", [user_id]),
        ("workspace_memberships", "user_id", [user_id]),
        ("delegated_credential_scopes", "credential_id", credentials),
        ("delegated_credential_runs", "credential_id", credentials),
        ("delegated_credential_usage", "credential_id", credentials),
    ):
        assert db.execute(
            sql.SQL("SELECT count(*) FROM {} WHERE {} = ANY(%s::uuid[])").format(
                sql.Identifier(table), sql.Identifier(key)
            ),
            (ids,),
        ).fetchone() == (0,), table
    assert db.execute(
        "SELECT is_active, password_hash FROM users WHERE id = %s", (user_id,)
    ).fetchone() == (False, None)
    retained = db.execute(
        "SELECT id::text, revoked_at IS NOT NULL FROM delegated_credentials WHERE user_id = %s",
        (user_id,),
    ).fetchall()
    assert set(retained) == {(used_id, True), (fixed_id, True)}
    assert db.execute(
        "SELECT delegated_credential_id::text FROM command_receipts WHERE result_id = %s",
        (study,),
    ).fetchone() == (used_id,)
    assert db.execute(
        "SELECT name, slug FROM workspaces WHERE id = %s", (workspace_id,)
    ).fetchone() == (f"Workspace {workspace_id}", f"workspace-{workspace_id}")
    assert db.execute(
        "SELECT workspace_id::text FROM experiments WHERE id = %s", (study,)
    ).fetchone() == (workspace_id,)
    assert db.execute(
        "SELECT actor, ip_address, user_agent FROM audit_logs WHERE target_id = %s", (study,)
    ).fetchone() == ("Renamed", None, None)
    assert db.execute(
        "SELECT ip_address, user_agent FROM audit_logs WHERE target_id = %s", (other,)
    ).fetchone() == ("192.0.2.84", "Other Browser")
    assert db.execute(
        "SELECT actor, before_json, after_json FROM audit_logs WHERE target_id = %s",
        (legacy_request,),
    ).fetchone() == (
        "Former reviewer",
        {"status": "pending", "workspace_name": "Member workspace"},
        {"status": "declined", "workspace_slug": "member-workspace"},
    )


@pytest.mark.parametrize("changed_label", ["name", "slug"])
def test_delete_removes_account_without_receipts_and_targets_only_approved_workspace(
    owner_db, admin_client, mail, changed_label
):
    email = "privacy-no-receipt@example.test"
    unrelated_id = commit_workspace(WORKSPACE_SLUG, "Unrelated workspace")
    request_id = commit_access_request(email=email, organization=None)
    approved = admin_client.post(APPROVE.format(request_id), json={"grant_demo_workspace": False})
    assert approved.status_code == 200, approved.text
    user = approved.json()["user"]
    workspace = user["memberships"][0]
    workspace_id = workspace["workspace_id"]
    assert workspace["workspace_slug"] == f"{WORKSPACE_SLUG}-2"

    occupied_slug = f"workspace-{workspace_id}"
    commit_workspace(occupied_slug, "Another workspace")
    if changed_label == "name":
        owner_db.execute(
            "UPDATE workspaces SET name = 'Changed name' WHERE id = %s", (workspace_id,)
        )
        expected_labels = ("Changed name", f"{occupied_slug}-2")
    else:
        owner_db.execute(
            "UPDATE workspaces SET slug = 'changed-slug' WHERE id = %s", (workspace_id,)
        )
        expected_labels = (f"Workspace {workspace_id}", "changed-slug")

    with pytest.raises(psycopg.errors.RaiseException, match="No user or access request"):
        _run_sql(owner_db, "delete-personal-data.sql", "mistyped@example.test")
    assert _run_sql(owner_db, "export-personal-data.sql", email)["users"][0]["id"] == user["id"]

    _run_sql(owner_db, "delete-personal-data.sql", email)

    assert owner_db.execute("SELECT 1 FROM users WHERE id = %s", (user["id"],)).fetchone() is None
    assert (
        owner_db.execute(
            "SELECT name, slug FROM workspaces WHERE id = %s", (workspace_id,)
        ).fetchone()
        == expected_labels
    )
    assert owner_db.execute(
        "SELECT name, slug FROM workspaces WHERE id = %s", (unrelated_id,)
    ).fetchone() == ("Unrelated workspace", WORKSPACE_SLUG)
    approval_snapshot = owner_db.execute(
        "SELECT after_json FROM audit_logs WHERE target_type = 'access_request' AND target_id = %s",
        (str(request_id),),
    ).fetchone()[0]
    assert approval_snapshot["workspace_id"] == workspace_id
    assert "workspace_slug" not in approval_snapshot


def test_delete_matches_a_request_without_an_account(owner_db):
    email = "privacy-request-only@example.test"
    request_id = commit_access_request(email=email)

    identities, counts = _run_sql(owner_db, "delete-personal-data.sql", email)

    assert identities == [("access_requests", str(request_id), email)]
    assert counts["users"] == 0 and counts["access_requests"] == 1
    assert (
        owner_db.execute("SELECT 1 FROM access_requests WHERE id = %s", (request_id,)).fetchone()
        is None
    )
