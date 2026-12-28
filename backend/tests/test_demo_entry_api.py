"""The read-only demo entry on PostgreSQL: who it serves, what it can do, how it ends."""

from __future__ import annotations

import re
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.admission import PreparationSlot
from app.core import mail
from app.core.clock import utc_now
from app.core.rate_limit import AUTH_LIMIT, LOGIN_LIMIT, limiter
from app.db.ensure_demo_user import DemoUserError, deactivate_demo_user, ensure_demo_user
from app.main import app
from app.models.domain import (
    Experiment,
    Role,
    Run,
    User,
    UserRole,
    UserSession,
    Workspace,
    WorkspaceMembership,
)
from app.services import scientific_admission
from app.workers.session_purge import purge_once
from tests.password_fixtures import suite_password_hash

pytestmark = pytest.mark.integration

DEMO_EMAIL = "demo@fermplot.test"
OTHER_EMAIL = "scientist@fermplot.test"
DEMO_WORKSPACE = UUID("00000000-0000-0000-0000-00000000de01")
OTHER_WORKSPACE = UUID("00000000-0000-0000-0000-00000000de02")
DEMO_RUN = UUID("00000000-0000-0000-0000-00000000de11")
DEMO_STUDY = UUID("00000000-0000-0000-0000-00000000de21")


def _role_id(db: Session, name: str) -> UUID:
    return db.query(Role.id).filter(Role.name == name).scalar()


@pytest.fixture
def demo(guarded_database, monkeypatch):
    """Seed a demo workspace with one run and study, and its password-less viewer."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("JWT_SECRET", "demo-entry-suite-secret-of-sufficient-length")
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    monkeypatch.setenv("DEMO_USER_EMAIL", DEMO_EMAIL)
    monkeypatch.delenv("DEMO_SESSION_HOURS", raising=False)
    monkeypatch.setenv("DEMO_WORKSPACE_SLUG", "demo-lab")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        db.add_all(
            [
                Workspace(id=DEMO_WORKSPACE, slug="demo-lab", name="Demo Lab", status="active"),
                Workspace(id=OTHER_WORKSPACE, slug="private", name="Private", status="active"),
            ]
        )
        db.flush()
        db.add(Run(id=DEMO_RUN, workspace_id=DEMO_WORKSPACE, name="demo run", status="completed"))
        db.add(Experiment(id=DEMO_STUDY, workspace_id=DEMO_WORKSPACE, name="Demo study"))
        db.add(User(email=OTHER_EMAIL, display_name="Scientist", is_active=True))
        db.commit()
        ensure_demo_user(db, email=DEMO_EMAIL)
    with TestClient(app) as client:
        yield client, engine
    engine.dispose()


def _demo_user(db: Session) -> User:
    return db.query(User).filter(User.email == DEMO_EMAIL).one()


def _start(client: TestClient, ip: str = "198.51.100.1"):
    return client.post("/api/auth/demo", headers={"X-Real-IP": ip})


def _available(client: TestClient) -> bool:
    answered = client.get("/api/auth/demo")
    assert answered.status_code == 200
    return answered.json()["available"]


def test_a_visitor_gets_a_viewer_session_on_the_demo_workspace(demo):
    client, _ = demo

    assert _available(client) is True
    answered = _start(client)

    assert answered.status_code == 200, answered.text
    body = answered.json()
    assert DEMO_EMAIL not in answered.text
    assert body["demo"] is True
    assert body["platform_roles"] == []
    assert body["active_workspace"]["id"] == str(DEMO_WORKSPACE)
    assert body["active_workspace"]["role"] == "viewer"
    assert {"fermplot_access", "fermplot_refresh"} <= set(client.cookies.keys())
    me = client.get("/api/auth/me")
    assert me.json()["demo"] is True
    assert DEMO_EMAIL not in me.text
    assert DEMO_EMAIL not in client.post("/api/auth/refresh").text


@pytest.mark.parametrize(
    ("slug", "expected"), [("demo-lab", str(DEMO_WORKSPACE)), ("private", None)]
)
def test_the_principal_names_the_example_workspace_only_to_its_members(
    demo, monkeypatch, slug, expected
):
    client, _ = demo
    assert _start(client).status_code == 200
    monkeypatch.setenv("DEMO_WORKSPACE_SLUG", slug)

    assert client.get("/api/auth/me").json()["example_workspace_id"] == expected


def test_the_demo_session_reads_the_workspace_and_writes_nothing(demo):
    client, _ = demo
    assert _start(client).status_code == 200

    runs = client.get("/api/runs")
    experiments = client.get("/api/experiments")
    assert runs.status_code == 200
    assert str(DEMO_RUN) in runs.text
    assert experiments.status_code == 200
    assert str(DEMO_STUDY) in experiments.text

    upload = client.post(
        "/api/upload", files={"file": ("probe.csv", b"time,od\n0,1\n", "text/csv")}
    )
    board = client.post(
        "/api/boards",
        json={"title": "Draft", "items": []},
        headers={"Idempotency-Key": f"demo-board-{uuid4().hex}"},
    )
    assert [upload.status_code, board.status_code] == [403, 403]


def test_the_demo_session_reads_no_other_members_address(demo):
    client, engine = demo
    with Session(engine) as db:
        scientist = db.query(User).filter(User.email == OTHER_EMAIL).one()
        membership = WorkspaceMembership(
            workspace_id=DEMO_WORKSPACE,
            user_id=scientist.id,
            role_id=_role_id(db, "scientist"),
            is_active=True,
        )
        db.add(membership)
        db.flush()
        db.get_one(Experiment, DEMO_STUDY).owner_membership_id = membership.id
        db.commit()
    assert _start(client).status_code == 200

    owners = client.get("/api/experiments/owners")
    by_address = client.get("/api/experiments/owners", params={"search": "scientist@"})
    reads = [
        owners,
        by_address,
        client.get("/api/experiments"),
        client.get(f"/api/experiments/{DEMO_STUDY}"),
        client.get(f"/api/experiments/{DEMO_STUDY}/activity"),
        client.get("/api/runs"),
        client.get(f"/api/runs/{DEMO_RUN}"),
    ]

    assert [read.status_code for read in reads] == [200] * len(reads)
    assert "Scientist" in {row["display_name"] for row in owners.json()["owners"]}
    assert by_address.json()["total"] == 0
    assert all(OTHER_EMAIL not in read.text for read in reads)


def test_the_demo_session_lists_no_viewer_member_as_an_owner(demo):
    client, engine = demo
    with Session(engine) as db:
        scientist = db.query(User).filter(User.email == OTHER_EMAIL).one()
        tester = User(email="jane@fermplot.test", display_name="Jane Doe", is_active=True)
        db.add(tester)
        db.flush()
        db.add_all(
            [
                WorkspaceMembership(
                    workspace_id=DEMO_WORKSPACE,
                    user_id=scientist.id,
                    role_id=_role_id(db, "scientist"),
                    is_active=True,
                ),
                WorkspaceMembership(
                    workspace_id=DEMO_WORKSPACE,
                    user_id=tester.id,
                    role_id=_role_id(db, "viewer"),
                    is_active=True,
                ),
            ]
        )
        db.commit()
    assert _start(client).status_code == 200

    owners = client.get("/api/experiments/owners", params={"limit": 200})
    probe = client.get("/api/experiments/owners", params={"search": "Jane"})

    assert owners.status_code == 200, owners.text
    assert [row["display_name"] for row in owners.json()["owners"]] == ["Scientist"]
    assert owners.json()["total"] == 1
    assert probe.json() == {"owners": [], "total": 0, "limit": 50, "offset": 0}


def test_the_demo_session_cannot_select_another_workspace(demo):
    client, _ = demo
    assert _start(client).status_code == 200

    answered = client.get("/api/runs", headers={"X-Workspace-ID": str(OTHER_WORKSPACE)})

    assert answered.status_code == 404
    assert answered.json()["detail"] == {"code": "workspace_not_found"}


def test_starting_demo_sessions_is_rate_limited_per_address(demo, monkeypatch):
    client, _ = demo
    burst = int(re.match(r"\s*(\d+)", LOGIN_LIMIT).group(1))
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()

    first = [_start(client, ip="203.0.113.9").status_code for _ in range(burst + 1)]
    second = _start(TestClient(app), ip="203.0.113.10")
    limiter.reset()

    assert first[:burst] == [200] * burst
    assert first[-1] == 429
    assert second.status_code == 200


def test_ipv6_visitors_share_one_budget_per_64(demo, monkeypatch):
    client, _ = demo
    burst = int(re.match(r"\s*(\d+)", LOGIN_LIMIT).group(1))
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()

    same_64 = [
        _start(TestClient(app), ip=f"2001:db8:1:1::{index + 1:x}").status_code
        for index in range(burst + 1)
    ]
    next_64 = _start(TestClient(app), ip="2001:db8:1:2::1")
    limiter.reset()

    assert same_64[:burst] == [200] * burst
    assert same_64[-1] == 429
    assert next_64.status_code == 200


def test_an_ipv4_mapped_address_shares_the_ipv4_budget(demo, monkeypatch):
    client, _ = demo
    burst = int(re.match(r"\s*(\d+)", LOGIN_LIMIT).group(1))
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()

    plain = [_start(client, ip="203.0.113.20").status_code for _ in range(burst)]
    mapped = _start(TestClient(app), ip="::ffff:203.0.113.20")
    other_mapped = _start(TestClient(app), ip="::ffff:203.0.113.21")
    limiter.reset()

    assert plain == [200] * burst
    assert mapped.status_code == 429
    assert other_mapped.status_code == 200


def test_another_users_session_is_unaffected_by_the_demo_flag(demo):
    client, engine = demo
    with Session(engine) as db:
        db.execute(
            text("UPDATE users SET password_hash = :hash WHERE email = :email"),
            {"hash": suite_password_hash("scientist-suite-password"), "email": OTHER_EMAIL},
        )
        db.commit()

    answered = client.post(
        "/api/auth/login", json={"email": OTHER_EMAIL, "password": "scientist-suite-password"}
    )

    assert answered.status_code == 200
    assert answered.json()["demo"] is False


def test_a_signed_in_user_keeps_their_session_when_asking_for_the_demo(demo):
    client, engine = demo
    with Session(engine) as db:
        db.execute(
            text("UPDATE users SET password_hash = :hash WHERE email = :email"),
            {"hash": suite_password_hash("scientist-suite-password"), "email": OTHER_EMAIL},
        )
        db.commit()
    signed_in = client.post(
        "/api/auth/login", json={"email": OTHER_EMAIL, "password": "scientist-suite-password"}
    )
    assert signed_in.status_code == 200
    client.cookies.delete("fermplot_access")

    answered = _start(client)

    assert answered.status_code == 409
    assert answered.json()["detail"] == {"code": "signed_in"}
    assert answered.headers.get_list("set-cookie") == []
    assert client.post("/api/auth/refresh").json()["email"] == OTHER_EMAIL


def test_a_demo_visitor_can_open_the_demo_again(demo):
    client, _ = demo
    assert _start(client).status_code == 200

    assert _start(client).status_code == 200


def test_without_the_setting_there_is_no_demo(demo, monkeypatch):
    client, _ = demo
    monkeypatch.delenv("DEMO_USER_EMAIL")

    answered = _start(client)

    assert answered.status_code == 404
    assert answered.headers.get_list("set-cookie") == []
    assert _available(client) is False


def _grant_admin_role(db: Session, user: User) -> None:
    db.query(WorkspaceMembership).filter(WorkspaceMembership.user_id == user.id).update(
        {WorkspaceMembership.role_id: _role_id(db, "admin")}
    )


def _set_password(db: Session, user: User) -> None:
    user.password_hash = suite_password_hash("demo-suite-password")


def _add_second_membership(db: Session, user: User) -> None:
    db.add(
        WorkspaceMembership(
            workspace_id=OTHER_WORKSPACE,
            user_id=user.id,
            role_id=_role_id(db, "viewer"),
            is_active=True,
        )
    )


def _grant_platform_role(db: Session, user: User) -> None:
    db.add(UserRole(user_id=user.id, role_id=_role_id(db, "admin")))


def _deactivate(db: Session, user: User) -> None:
    user.is_active = False


def _point_at_missing_account(db: Session, user: User) -> None:
    user.email = "renamed@fermplot.test"


@pytest.mark.parametrize(
    "misconfigure",
    [
        _grant_admin_role,
        _set_password,
        _add_second_membership,
        _grant_platform_role,
        _deactivate,
        _point_at_missing_account,
    ],
)
def test_a_misconfigured_demo_account_is_never_served(demo, misconfigure):
    client, engine = demo
    with Session(engine) as db:
        misconfigure(db, _demo_user(db))
        db.commit()

    answered = _start(client)

    assert answered.status_code == 503
    assert answered.json()["detail"] == {"code": "demo_unavailable"}
    assert answered.headers.get_list("set-cookie") == []
    assert _available(client) is False


@pytest.mark.parametrize(
    "misconfigure",
    [_grant_admin_role, _set_password, _add_second_membership, _grant_platform_role],
)
def test_an_open_demo_session_stops_refreshing_once_the_account_is_misconfigured(
    demo, misconfigure
):
    client, engine = demo
    assert _start(client).status_code == 200
    with Session(engine) as db:
        misconfigure(db, _demo_user(db))
        db.commit()

    refused = client.post("/api/auth/refresh")

    assert refused.status_code == 401
    assert refused.json()["detail"] == {"code": "invalid_refresh_token"}
    with Session(engine) as db:
        live = db.execute(
            text("SELECT count(*) FROM user_sessions WHERE user_id = :id AND revoked_at IS NULL"),
            {"id": _demo_user(db).id},
        ).scalar()
    assert live == 0


def test_a_cross_origin_page_cannot_start_a_demo_session(demo):
    client, _ = demo

    answered = client.post("/api/auth/demo", headers={"Origin": "https://evil.example"})

    assert answered.status_code == 403
    assert answered.headers.get_list("set-cookie") == []


def test_one_visitor_signing_out_leaves_another_signed_in(demo):
    first, _ = demo
    second = TestClient(app)
    assert _start(first).status_code == 200
    assert _start(second, ip="198.51.100.2").status_code == 200

    assert first.post("/api/auth/logout").status_code == 204

    assert second.post("/api/auth/refresh").status_code == 200
    assert first.post("/api/auth/refresh").status_code == 401


def test_a_demo_session_is_not_refreshed_past_its_cap(demo, monkeypatch):
    client, engine = demo
    monkeypatch.setenv("DEMO_SESSION_HOURS", "2")
    assert _start(client).status_code == 200
    with Session(engine) as db:
        db.execute(
            text("UPDATE user_sessions SET created_at = created_at - :age"),
            {"age": timedelta(hours=2, minutes=1)},
        )
        db.commit()

    refused = client.post("/api/auth/refresh")

    assert refused.status_code == 401
    assert refused.json()["detail"] == {"code": "invalid_refresh_token"}


def test_a_demo_session_inside_its_cap_refreshes(demo, monkeypatch):
    client, engine = demo
    monkeypatch.setenv("DEMO_SESSION_HOURS", "2")
    assert _start(client).status_code == 200
    with Session(engine) as db:
        db.execute(
            text("UPDATE user_sessions SET created_at = created_at - :age"),
            {"age": timedelta(hours=1, minutes=59)},
        )
        db.commit()

    assert client.post("/api/auth/refresh").status_code == 200


def test_each_demo_visitor_has_their_own_rate_budget(demo, monkeypatch):
    client, _ = demo
    assert _start(client).status_code == 200
    burst = int(re.match(r"\s*(\d+)", AUTH_LIMIT).group(1))
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()

    first = [
        client.get("/api/auth/me", headers={"X-Real-IP": "203.0.113.1"}).status_code
        for _ in range(burst + 1)
    ]
    second = client.get("/api/auth/me", headers={"X-Real-IP": "203.0.113.2"})
    limiter.reset()

    assert first[:burst] == [200] * burst
    assert first[-1] == 429
    assert second.status_code == 200


def _session_ids(engine) -> set[UUID]:
    with Session(engine) as db:
        return {row.id for row in db.query(UserSession.id)}


def test_the_purge_deletes_only_sessions_no_token_can_use(demo):
    client, engine = demo
    assert _start(client).status_code == 200
    live_demo = _session_ids(engine)
    signed_out = TestClient(app)
    assert _start(signed_out, ip="198.51.100.2").status_code == 200
    assert signed_out.post("/api/auth/logout").status_code == 204
    assert _start(TestClient(app), ip="198.51.100.3").status_code == 200
    with Session(engine) as db:
        db.execute(
            text(
                "UPDATE user_sessions SET created_at = created_at - :age"
                " WHERE id = (SELECT id FROM user_sessions ORDER BY created_at DESC LIMIT 1)"
            ),
            {"age": timedelta(hours=4, minutes=16)},
        )
        other = db.query(User).filter(User.email == OTHER_EMAIL).one()
        now = utc_now()
        recent = UserSession(
            id=uuid4(),
            user_id=other.id,
            current_token_id=uuid4().hex,
            created_at=now - timedelta(days=20),
            last_rotated_at=now - timedelta(days=13),
        )
        stale = UserSession(
            id=uuid4(),
            user_id=other.id,
            current_token_id=uuid4().hex,
            created_at=now - timedelta(days=30),
            last_rotated_at=now - timedelta(days=15),
        )
        outlived = UserSession(
            id=uuid4(),
            user_id=other.id,
            current_token_id=uuid4().hex,
            created_at=now - timedelta(days=31),
            last_rotated_at=now - timedelta(minutes=1),
        )
        db.add_all([recent, stale, outlived])
        db.commit()
        recent_id = recent.id

    purged = purge_once(sessionmaker(bind=engine))

    assert purged == 4
    assert _session_ids(engine) == live_demo | {recent_id}
    assert client.post("/api/auth/refresh").status_code == 200


DEMO_COMPARE = (
    "post",
    "/api/runs/compare",
    {"series_representation": "acquisition-v2", "run_ids": [str(DEMO_RUN)]},
)
HEAVY_DEMO_READS = [
    DEMO_COMPARE,
    ("get", f"/api/runs/{DEMO_RUN}/export", None),
    ("get", f"/api/experiments/{DEMO_STUDY}/export", None),
]


def _heavy_read(client: TestClient, method: str, path: str, body: dict | None, ip: str):
    return client.request(method, path, json=body, headers={"X-Real-IP": ip})


@pytest.mark.parametrize(("method", "path", "body"), HEAVY_DEMO_READS)
def test_demo_visitors_share_the_minute_limit_on_heavy_reads(demo, monkeypatch, method, path, body):
    client, _ = demo
    monkeypatch.setitem(scientific_admission.PREPARATION_MINUTE_LIMITS, "principal", 2)
    second = TestClient(app)
    assert _start(client).status_code == 200
    assert _start(second, ip="198.51.100.2").status_code == 200

    first_visitor = [
        _heavy_read(client, method, path, body, "198.51.100.1").status_code for _ in range(2)
    ]
    refused = _heavy_read(second, method, path, body, "198.51.100.2")

    assert 429 not in first_visitor
    assert refused.status_code == 429
    assert refused.json()["detail"] == {
        "code": "preparation_rate_exceeded",
        "scope": "principal",
        "limit": 2,
    }


def test_demo_compare_limits_concurrency_per_session_and_across_the_workspace(demo, monkeypatch):
    client, _ = demo
    # Hold the admissions beyond response teardown to exercise overlap without timing races.
    monkeypatch.setattr(PreparationSlot, "release", lambda self: None)

    def new_visitor():
        client.cookies.clear()
        assert _start(client).status_code == 200

    def compare():
        return _heavy_read(client, *DEMO_COMPARE, ip="198.51.100.1")

    new_visitor()
    assert compare().status_code == 200
    assert compare().status_code == 200
    assert client.post("/api/auth/refresh").status_code == 200
    refused = compare()
    assert refused.status_code == 429
    assert refused.json()["detail"] == {
        "code": "preparation_concurrency_exceeded",
        "scope": "principal",
        "limit": 2,
    }

    for _ in range(3):
        new_visitor()
        assert compare().status_code == 200
        assert compare().status_code == 200

    new_visitor()
    refused = compare()
    assert refused.status_code == 429
    assert refused.json()["detail"] == {
        "code": "preparation_concurrency_exceeded",
        "scope": "workspace",
        "limit": 8,
    }


@pytest.mark.parametrize(("method", "path", "body"), HEAVY_DEMO_READS)
def test_a_member_takes_no_demo_ceiling_on_heavy_reads(demo, monkeypatch, method, path, body):
    client, engine = demo
    monkeypatch.setitem(scientific_admission.PREPARATION_MINUTE_LIMITS, "principal", 2)
    with Session(engine) as db:
        member = db.query(User).filter(User.email == OTHER_EMAIL).one()
        member.password_hash = suite_password_hash("scientist-suite-password")
        db.add(
            WorkspaceMembership(
                workspace_id=DEMO_WORKSPACE,
                user_id=member.id,
                role_id=_role_id(db, "viewer"),
                is_active=True,
            )
        )
        db.commit()
    assert (
        client.post(
            "/api/auth/login",
            json={"email": OTHER_EMAIL, "password": "scientist-suite-password"},
        ).status_code
        == 200
    )

    answers = [_heavy_read(client, method, path, body, "198.51.100.1") for _ in range(3)]

    assert [answer.status_code for answer in answers] == [answers[0].status_code] * 3
    assert answers[0].status_code != 429


def test_deactivating_the_demo_account_ends_its_sessions_at_once(demo):
    client, engine = demo
    assert _start(client).status_code == 200
    with Session(engine) as db:
        _demo_user(db).is_active = False
        db.commit()

    assert client.get("/api/runs").status_code == 401


def test_closing_the_demo_ends_open_sessions_even_after_the_setting_is_gone(demo, monkeypatch):
    client, engine = demo
    assert _start(client).status_code == 200
    with Session(engine) as db:
        assert deactivate_demo_user(db, email=DEMO_EMAIL) == 1
    monkeypatch.delenv("DEMO_USER_EMAIL")

    assert client.get("/api/runs").status_code == 401
    assert client.post("/api/auth/refresh").status_code == 401


def test_forgot_password_never_mails_the_demo_address(demo, monkeypatch):
    client, _ = demo
    sent: list[str] = []
    monkeypatch.setattr(mail, "send_email", lambda *, to, **_: sent.append(to) or True)

    demo_answer = client.post("/api/auth/forgot-password", json={"email": DEMO_EMAIL})
    other_answer = client.post("/api/auth/forgot-password", json={"email": OTHER_EMAIL})

    assert demo_answer.status_code == other_answer.status_code == 202
    assert demo_answer.json() == other_answer.json()
    assert sent == [OTHER_EMAIL]


def test_provisioning_refuses_to_turn_a_real_account_into_the_demo(demo):
    _, engine = demo
    with Session(engine) as db:
        db.query(User).filter(User.email == OTHER_EMAIL).one().password_hash = suite_password_hash(
            "scientist-suite-password"
        )
        db.commit()

        with pytest.raises(DemoUserError, match="has a password"):
            ensure_demo_user(db, email=OTHER_EMAIL)

        other = db.query(User).filter(User.email == OTHER_EMAIL).one()
        assert db.query(WorkspaceMembership).filter_by(user_id=other.id).count() == 0


def test_provisioning_twice_changes_nothing(demo):
    _, engine = demo
    with Session(engine) as db:
        result = ensure_demo_user(db, email=DEMO_EMAIL)

    assert result.changes == ()
