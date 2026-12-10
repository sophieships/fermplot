"""Replacing a loaded corpus retires its workspace and loads into a fresh one under the same slug."""

from __future__ import annotations

import io
import os
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.core.digests import sha256_hex, short_fingerprint
from app.db.corpus.loader import load_corpus
from app.db.load_demo_corpus import DemoCorpusLoadError, load_demo_corpus, main
from app.models.domain import (
    AuditLog,
    CorpusLoad,
    DataSource,
    DelegatedCredential,
    Role,
    Run,
    User,
    Workspace,
    WorkspaceMembership,
)
from app.services.upload_storage import resolve_upload_storage_dir
from tests.corpus_loader_fixtures import (
    DEMO_AUTHOR_EMAIL,
    _one_entry_manifest,
    _seed_demo_author,
    _seed_workspace,
)

REPLACED_ON = date(2026, 10, 14)


@pytest.fixture()
def session():
    """Open one session on the guarded integration database."""
    engine = create_engine(os.environ["DATABASE_URL"])
    db = sessionmaker(bind=engine)()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


@pytest.fixture()
def loaded_workspace(session, tmp_path, monkeypatch):
    db = session
    workspace = _seed_workspace(db, "example-studies")
    _seed_demo_author(db, monkeypatch, workspace)
    workspace.name = "Example experiments"
    viewer = User(id=uuid4(), email="tester@example.com", display_name="Tester", is_active=True)
    db.add(viewer)
    db.flush()
    db.add(
        WorkspaceMembership(
            workspace_id=workspace.id,
            user_id=viewer.id,
            role_id=db.scalar(select(Role.id).where(Role.name == "viewer")),
            is_active=True,
        )
    )
    db.commit()
    load_demo_corpus(
        db,
        manifest_path=_one_entry_manifest(tmp_path / "old"),
        workspace_selector="example-studies",
        stream=io.StringIO(),
    )
    old_run_id = db.scalar(select(Run.id).where(Run.workspace_id == workspace.id))
    return workspace.id, viewer.id, old_run_id


def _replace(db, tmp_path, selector="example-studies", revision=1, **options):
    return load_demo_corpus(
        db,
        manifest_path=_one_entry_manifest(
            tmp_path / f"revision-{revision}", appended_newlines=revision
        ),
        workspace_selector=selector,
        stream=io.StringIO(),
        replace=True,
        today=REPLACED_ON,
        **options,
    )


@pytest.mark.integration
def test_replace_loads_into_a_fresh_workspace_and_archives_the_old_one_intact(
    session, tmp_path, loaded_workspace
):
    old_id, viewer_id, old_run_id = loaded_workspace
    user_run = Run(workspace_id=old_id, name="Uploaded by a tester", data_revision=0)
    session.add(user_run)
    session.commit()

    summary = _replace(session, tmp_path, retire_user_content=True)

    assert (summary.created, summary.failed) == (1, 0)
    session.expire_all()
    current = session.scalar(select(Workspace).where(Workspace.slug == "example-studies"))
    retired = session.get_one(Workspace, old_id)
    assert current.id != old_id
    assert (current.name, current.status) == ("Example experiments", "active")
    assert (retired.slug, retired.name, retired.status) == (
        "example-studies-retired-20261014",
        "Example experiments (retired 2026-10-14)",
        "archived",
    )
    new_runs = session.scalars(select(Run.id).where(Run.workspace_id == current.id)).all()
    assert len(new_runs) == 1
    assert old_run_id not in new_runs
    assert set(session.scalars(select(Run.id).where(Run.workspace_id == old_id))) == {
        old_run_id,
        user_run.id,
    }
    assert (
        session.scalar(select(CorpusLoad.actor_label).where(CorpusLoad.workspace_id == old_id))
        == "fermPlot demo data"
    )
    memberships = {
        (row.workspace_id, row.is_active)
        for row in session.scalars(
            select(WorkspaceMembership).where(WorkspaceMembership.user_id == viewer_id)
        )
    }
    assert memberships == {(old_id, False), (current.id, True)}
    old_source_id = session.scalar(select(DataSource.id).where(DataSource.workspace_id == old_id))
    assert (resolve_upload_storage_dir() / str(old_source_id)).is_dir()


@pytest.mark.integration
def test_a_second_replace_on_the_same_day_archives_under_the_next_free_slug(
    session, tmp_path, loaded_workspace
):
    first_id, viewer_id, _ = loaded_workspace
    _replace(session, tmp_path, revision=1)
    second_id = session.scalar(select(Workspace.id).where(Workspace.slug == "example-studies"))

    summary = _replace(session, tmp_path, revision=2)

    assert (summary.created, summary.failed) == (1, 0)
    session.expire_all()
    workspaces = {
        row.id: (row.slug, row.name, row.status)
        for row in session.scalars(select(Workspace).where(Workspace.slug.like("example-studies%")))
    }
    current_id = session.scalar(select(Workspace.id).where(Workspace.slug == "example-studies"))
    assert len({first_id, second_id, current_id}) == 3
    assert workspaces == {
        first_id: (
            "example-studies-retired-20261014",
            "Example experiments (retired 2026-10-14)",
            "archived",
        ),
        second_id: (
            "example-studies-retired-20261014-2",
            "Example experiments (retired 2026-10-14, 2)",
            "archived",
        ),
        current_id: ("example-studies", "Example experiments", "active"),
    }
    assert (
        session.scalar(select(func.count()).select_from(Run).where(Run.workspace_id == current_id))
        == 1
    )
    active_memberships = set(
        session.scalars(
            select(WorkspaceMembership.workspace_id).where(
                WorkspaceMembership.user_id == viewer_id, WorkspaceMembership.is_active.is_(True)
            )
        )
    )
    assert active_memberships == {current_id}


@pytest.mark.integration
def test_replace_by_workspace_id_loads_into_the_replacement(session, tmp_path, loaded_workspace):
    old_id, _, _ = loaded_workspace

    summary = _replace(session, tmp_path, selector=str(old_id))

    assert (summary.created, summary.failed) == (1, 0)
    session.expire_all()
    current = session.scalar(select(Workspace).where(Workspace.slug == "example-studies"))
    assert current.id != old_id
    assert session.scalar(select(func.count(Run.id)).where(Run.workspace_id == current.id)) == 1


@pytest.mark.integration
def test_a_corrupt_new_corpus_is_refused_before_the_workspace_is_retired(
    session, tmp_path, loaded_workspace
):
    old_id, _, _ = loaded_workspace
    manifest = _one_entry_manifest(tmp_path / "new", appended_newlines=1)
    csv_path = next((tmp_path / "new").glob("*.csv"))
    csv_path.write_bytes(csv_path.read_bytes() + b"tampered\n")

    with pytest.raises(DemoCorpusLoadError, match="checksum"):
        load_demo_corpus(
            session,
            manifest_path=manifest,
            workspace_selector="example-studies",
            stream=io.StringIO(),
            replace=True,
            today=REPLACED_ON,
        )

    session.expire_all()
    assert session.get_one(Workspace, old_id).status == "active"
    assert session.scalar(select(Workspace.id).where(Workspace.slug.like("%retired%"))) is None


@pytest.mark.integration
def test_replace_refuses_and_writes_nothing_when_the_workspace_holds_user_runs(
    session, tmp_path, loaded_workspace
):
    old_id, _, old_run_id = loaded_workspace
    session.add(Run(workspace_id=old_id, name="Uploaded by a tester", data_revision=0))
    session.commit()

    with pytest.raises(DemoCorpusLoadError, match="1 runs outside a corpus"):
        _replace(session, tmp_path)

    session.expire_all()
    workspace = session.get_one(Workspace, old_id)
    assert (workspace.slug, workspace.status) == ("example-studies", "active")
    assert session.scalar(select(Workspace.id).where(Workspace.slug.like("%retired%"))) is None
    assert session.get(Run, old_run_id) is not None


@pytest.mark.integration
def test_replace_refuses_when_the_retired_slug_would_not_fit(session, tmp_path, monkeypatch):
    slug = "s" * 90
    workspace = _seed_workspace(session, slug)
    _seed_demo_author(session, monkeypatch, workspace)
    load_demo_corpus(
        session,
        manifest_path=_one_entry_manifest(tmp_path / "old"),
        workspace_selector=slug,
        stream=io.StringIO(),
    )

    with pytest.raises(DemoCorpusLoadError, match="longer than a workspace allows"):
        _replace(session, tmp_path, selector=slug)

    session.expire_all()
    assert session.get_one(Workspace, workspace.id).status == "active"
    assert session.scalar(select(Workspace.id).where(Workspace.slug.like("%retired%"))) is None


@pytest.mark.integration
def test_a_dry_run_replace_describes_the_retirement_and_writes_nothing(
    session, tmp_path, loaded_workspace
):
    old_id, _, _ = loaded_workspace
    out = io.StringIO()

    load_demo_corpus(
        session,
        manifest_path=_one_entry_manifest(tmp_path / "new", appended_newlines=1),
        workspace_selector="example-studies",
        stream=out,
        replace=True,
        dry_run=True,
        today=REPLACED_ON,
    )

    assert "retired as:    example-studies-retired-20261014" in out.getvalue()
    assert "members moved: 2" in out.getvalue()
    session.expire_all()
    assert session.get_one(Workspace, old_id).status == "active"
    assert session.scalar(select(Workspace.id).where(Workspace.slug.like("%retired%"))) is None


@pytest.mark.integration
def test_replace_with_the_same_corpus_resumes_in_place(session, tmp_path, monkeypatch):
    workspace = _seed_workspace(session, "example-studies")
    _seed_demo_author(session, monkeypatch, workspace)
    manifest = _one_entry_manifest(tmp_path / "same")
    load_corpus(
        session,
        manifest,
        workspace=workspace,
        actor="fermPlot demo data",
        storage_root=tmp_path / "retained",
    )

    summary = load_demo_corpus(
        session,
        manifest_path=manifest,
        workspace_selector="example-studies",
        stream=io.StringIO(),
        replace=True,
        today=REPLACED_ON,
    )

    assert (summary.created, summary.skipped) == (0, 1)
    assert session.scalar(select(Workspace.status).where(Workspace.id == workspace.id)) == (
        "active"
    )


@pytest.mark.integration
def test_replace_audits_workspace_retirement_as_system_and_content_as_author(
    session, tmp_path, monkeypatch, loaded_workspace
):
    old_id, viewer_id, _ = loaded_workspace
    digest = sha256_hex(b"fp_retired-workspace-credential")
    credential_id = uuid4()
    credential = DelegatedCredential(
        id=credential_id,
        workspace_id=old_id,
        user_id=viewer_id,
        name="retired agent",
        secret_hash=digest,
        fingerprint=short_fingerprint(digest.encode()),
        role_ceiling="viewer",
        resource_mode="workspace",
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.add(credential)
    session.commit()

    manifest = _one_entry_manifest(tmp_path / "new", appended_newlines=1)
    monkeypatch.setattr("app.db.database.SessionLocal", lambda: session, raising=False)
    assert main(["--manifest", str(manifest), "--workspace", "example-studies", "--replace"]) == 0

    revoked = session.get_one(DelegatedCredential, credential_id)
    assert revoked.revoked_at is not None
    assert revoked.revoked_reason == "workspace_archived"
    audited = session.scalars(
        select(AuditLog).where(
            AuditLog.target_type == "delegated_credential",
            AuditLog.target_id == str(credential_id),
        )
    ).all()
    assert [
        (row.actor, row.principal_id, row.workspace_id, row.after_json["revoked_reason"])
        for row in audited
    ] == [("load_demo_corpus", None, old_id, "workspace_archived")]

    current_id = session.scalar(select(Workspace.id).where(Workspace.slug == "example-studies"))
    audited = session.scalars(
        select(AuditLog)
        .where(AuditLog.target_type == "user", AuditLog.target_id == str(viewer_id))
        .order_by(AuditLog.id)
    ).all()
    assert [(row.actor, row.principal_id, row.after_json) for row in audited] == [
        (
            "load_demo_corpus",
            None,
            {"event": "membership_revoked", "workspace_id": str(old_id), "role": None},
        ),
        (
            "load_demo_corpus",
            None,
            {"event": "membership_assigned", "workspace_id": str(current_id), "role": "viewer"},
        ),
    ]
    run_id = session.scalars(select(Run.id).where(Run.workspace_id == current_id)).one()
    author_id = session.scalar(select(User.id).where(User.email == DEMO_AUTHOR_EMAIL))
    run_audits = session.scalars(
        select(AuditLog).where(AuditLog.target_type == "run", AuditLog.target_id == str(run_id))
    ).all()
    assert {(row.actor, row.principal_id) for row in run_audits} == {
        ("fermPlot demo data", author_id)
    }
