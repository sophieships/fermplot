"""Run the operator's personal data SQL against a real account and audit trail."""

from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy.engine import make_url

from tests.factories.access_requests import APPROVE, commit_access_request
from tests.factories.access_requests import admin as admin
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


def _run_sql(db, script: str):
    with db.transaction():
        db.execute("SELECT set_config('fermplot.privacy_email', %s, true)", (f" {EMAIL.upper()} ",))
        db.execute((SCRIPTS / "personal-data-subject.sql").read_text())
        result = db.execute((SCRIPTS / script).read_text())
        if result.description is not None:
            return result.fetchone()[0]


def _study(client, headers):
    response = client.post(
        "/api/experiments",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={"name": "Feed screen", "experiment_type": "optimization"},
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _credential(client, headers):
    response = client.post(
        "/api/api-tokens",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={
            "name": EMAIL,
            "scopes": ["experiments:read", "experiments:draft"],
            "role_ceiling": "scientist",
            "resource_mode": "workspace",
        },
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    return payload["credential"]["id"], payload["secret"]


def _tables_with_personal_values(db):
    tables = db.execute(
        """
        SELECT relname FROM pg_class
        WHERE relnamespace = 'public'::regnamespace
          AND relkind IN ('r', 'p') AND NOT relispartition
        """
    ).fetchall()
    return [
        table
        for (table,) in tables
        if db.execute(
            sql.SQL(
                """
                SELECT 1 FROM public.{} AS row,
                     unnest(%s::text[]) AS personal(value)
                WHERE strpos(lower((to_jsonb(row) - %s)::text), lower(personal.value)) > 0
                LIMIT 1
                """
            ).format(sql.Identifier(table)),
            ([EMAIL, IP, BROWSER], ["actor"] if table == "audit_logs" else []),
        ).fetchone()
    ]


@pytest.mark.core
def test_export_and_delete_one_person(guarded_database, api_client, admin, mail, monkeypatch):
    monkeypatch.setenv("FEATURE_AGENT_ACCESS_ENABLED", "true")
    client = api_client(lifespan=False, base_url="https://app.example")
    operator_client = api_client(lifespan=False, base_url="https://app.example")
    request_id = commit_access_request(email=EMAIL)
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
    study = _study(operator_client, workspace | person | {"Authorization": f"Bearer {secret}"})
    commit_membership(admin.id, workspace_id, "admin")
    other = _study(
        operator_client,
        workspace | operator | {"X-Real-IP": "192.0.2.84", "User-Agent": "Other Browser"},
    )

    owner_uri = (
        make_url(guarded_database.migration_database_url)
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )
    with psycopg.connect(owner_uri, autocommit=True) as db:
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
                Jsonb({"email": EMAIL, "display_name": "Former Name", "status": "pending"}),
                Jsonb({"email": EMAIL, "display_name": "Former Name", "status": "declined"}),
            ),
        )

        exported = _run_sql(db, "export-personal-data.sql")
        assert [user["email"] for user in exported["users"]] == [EMAIL]
        assert [request["id"] for request in exported["access_requests"]] == [str(request_id)]
        assert [item["workspace_id"] for item in exported["workspace_memberships"]] == [
            workspace_id
        ]
        assert [item["user_id"] for item in exported["user_roles"]] == [user_id]
        assert {item["id"] for item in exported["delegated_credentials"]} == {
            unused_id,
            used_id,
        }
        assert {item["credential_id"] for item in exported["delegated_credential_scopes"]} == {
            unused_id,
            used_id,
        }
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

        _run_sql(db, "delete-personal-data.sql")

        assert _tables_with_personal_values(db) == []
        assert db.execute(
            "SELECT is_active, password_hash FROM users WHERE id = %s", (user_id,)
        ).fetchone() == (False, None)
        assert db.execute(
            "SELECT count(*) FROM user_sessions WHERE user_id = %s", (user_id,)
        ).fetchone() == (0,)
        assert db.execute(
            "SELECT count(*) FROM workspace_memberships WHERE user_id = %s", (user_id,)
        ).fetchone() == (0,)
        assert db.execute(
            "SELECT id::text, revoked_at IS NOT NULL FROM delegated_credentials WHERE user_id = %s",
            (user_id,),
        ).fetchall() == [(used_id, True)]
        assert db.execute(
            "SELECT delegated_credential_id::text FROM command_receipts WHERE result_id = %s",
            (study,),
        ).fetchone() == (used_id,)
        assert db.execute(
            "SELECT actor, ip_address, user_agent FROM audit_logs WHERE target_id = %s", (study,)
        ).fetchone() == ("Renamed", None, None)
        assert db.execute(
            "SELECT ip_address, user_agent FROM audit_logs WHERE target_id = %s", (other,)
        ).fetchone() == ("192.0.2.84", "Other Browser")
        assert db.execute(
            "SELECT actor, before_json, after_json FROM audit_logs WHERE target_id = %s",
            (legacy_request,),
        ).fetchone() == ("Former reviewer", {"status": "pending"}, {"status": "declined"})
