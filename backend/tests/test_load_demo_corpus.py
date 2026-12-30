"""Tests for the container-side demo-corpus loader entrypoint."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.passwords import verify_password
from app.db.adopt_canonical_units import adopt_canonical_units
from app.db.corpus.loader import MetricCatalogNotReadyError
from app.db.development_database import CANONICAL_UNIT_PLANS
from app.db.ensure_demo_author import main as ensure_author
from app.db.load_demo_corpus import (
    CorpusInventory,
    DemoCorpusLoadError,
    _progress_printer,
    _require_active_workspace,
    _summary_line,
    build_inventory,
    load_demo_corpus,
    main,
)
from app.models.domain import (
    AuditLog,
    CorpusLoad,
    CorpusLoadItem,
    DataSource,
    IngestionJob,
    MeasurementType,
    Role,
    Run,
    RunEvent,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)
from tests.corpus_loader_fixtures import (
    DEMO_AUTHOR_EMAIL,
    _one_entry_manifest,
    _seed_demo_author,
    _seed_workspace,
    adopt_corpus_gas_units,
)
from tests.factories.catalogue_units import read_canonical_unit_plan

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"
PREVIEW_MANIFEST = PREVIEW_DIR / "manifest.jsonl"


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


def _workspace(db, *, slug="demo-lab", status="active"):
    workspace = Workspace(slug=slug, name=slug.title(), status=status)
    db.add(workspace)
    db.commit()
    return workspace


@pytest.fixture()
def demo_workspace(session):
    return _workspace(session)


@pytest.fixture()
def author(session, monkeypatch, demo_workspace):
    return _seed_demo_author(session, monkeypatch, demo_workspace)


@pytest.mark.integration
def test_only_an_active_workspace_is_loaded_and_a_refusal_exits_two(session, monkeypatch, capsys):
    for status in ("archived", "quarantined"):
        _workspace(session, slug=f"{status}-lab", status=status)
        with pytest.raises(DemoCorpusLoadError, match=status):
            _require_active_workspace(session, f"{status}-lab")
    active = _workspace(session, slug="anything-at-all")
    assert _require_active_workspace(session, "anything-at-all").id == active.id
    assert _require_active_workspace(session, str(active.id)).id == active.id

    _patch_session(monkeypatch, session)
    arguments = ["--manifest", str(PREVIEW_MANIFEST), "--workspace", "demo-lab", "--dry-run"]
    assert main(arguments) == 2
    assert "ensure_demo_workspace" in capsys.readouterr().err


@pytest.mark.integration
def test_the_inventory_describes_the_manifest_and_refuses_an_unreadable_one(session, tmp_path):
    workspace = _workspace(session)
    manifest = tmp_path / "manifest.jsonl"
    with pytest.raises(DemoCorpusLoadError, match="/corpus"):
        build_inventory(session, manifest, workspace)
    manifest.write_text("{}\n")
    with pytest.raises(DemoCorpusLoadError, match="not loadable"):
        build_inventory(session, manifest, workspace)

    inventory = build_inventory(session, PREVIEW_MANIFEST, workspace)
    assert inventory.corpus_name == "company_history_preview"
    assert (inventory.entry_count, inventory.selected_count) == (12, 12)
    assert inventory.expected_measurement_count == 112389
    assert (inventory.already_completed, inventory.previously_failed) == (0, 0)
    assert inventory.never_attempted == 12
    assert inventory.is_resume is False
    lines = "\n".join(inventory.lines())
    assert all(shown in lines for shown in ("company_history_preview", "demo-lab", "112,389"))
    limited = build_inventory(session, PREVIEW_MANIFEST, workspace, limit=3)
    assert (limited.entry_count, limited.selected_count) == (12, 3)


@pytest.mark.integration
def test_the_inventory_reads_a_partial_ledger_as_a_resume(session):
    workspace = _workspace(session)
    entries = [json.loads(line) for line in PREVIEW_MANIFEST.read_text().splitlines()]
    ledger = CorpusLoad(
        workspace_id=workspace.id,
        corpus_name=entries[0]["corpus_name"],
        corpus_fingerprint=entries[0]["corpus_fingerprint"],
        manifest_schema_version=entries[0]["manifest_schema_version"],
        generator_revision=entries[0]["generator_revision"],
        expected_run_count=len(entries),
        actor_label="earlier-run",
        status="failed",
    )
    session.add(ledger)
    session.flush()
    for index, entry in enumerate(entries):
        session.add(
            CorpusLoadItem(
                workspace_id=workspace.id,
                corpus_load_id=ledger.id,
                corpus_run_key=entry["corpus_run_key"],
                entry_fingerprint=entry["entry_fingerprint"],
                csv_sha256=entry["csv_sha256"],
                truth_sha256=entry.get("truth_sha256"),
                status="completed" if index < 7 else ("failed" if index == 7 else "pending"),
            )
        )
    session.commit()

    inventory = build_inventory(session, PREVIEW_MANIFEST, workspace)
    assert (inventory.already_completed, inventory.previously_failed) == (7, 1)
    assert inventory.never_attempted == 4
    assert inventory.is_resume is True


def test_an_undeclared_measurement_total_reads_as_undeclared():
    inventory = CorpusInventory(
        manifest_path=Path("/corpus/x/manifest.jsonl"),
        corpus_name="x",
        corpus_fingerprint="0" * 64,
        generator_revision="v3-corpus-2",
        entry_count=1,
        expected_measurement_count=None,
        selected_count=1,
        workspace_slug="demo-lab",
        workspace_id=uuid4(),
        already_completed=0,
        previously_failed=0,
        never_attempted=1,
    )
    assert "not declared" in "\n".join(inventory.lines())


class _FakeSummary:
    """Minimal stand-in for the loader summary the progress hook formats."""

    created = 3
    adopted = 1
    skipped = 0
    failed = 0


def test_progress_prints_the_first_the_interval_and_the_last(capsys):
    ticks = iter(range(0, 1000))
    report = _progress_printer(every=5, stream=sys.stdout, clock=lambda: next(ticks))
    for processed in range(1, 13):
        report(processed, 12, _FakeSummary())
    printed = capsys.readouterr().out.splitlines()
    assert [line.split("/")[0].strip() for line in printed] == ["1", "5", "10", "12"]
    assert "eta=" in printed[0]
    assert "eta=" not in printed[-1]


def test_progress_states_elapsed_and_remaining_time_as_hours_minutes_seconds(capsys):
    ticks = iter(range(0, 1000))
    report = _progress_printer(every=0, stream=sys.stdout, clock=lambda: next(ticks) * 3725)
    report(1, 12, _FakeSummary())
    assert capsys.readouterr().out.rstrip().endswith("elapsed=1:02:05 eta=11:22:55")


@pytest.mark.integration
def test_load_refuses_a_demo_author_without_an_active_scientist_membership(
    session, author, monkeypatch
):
    workspace = _workspace(session, slug="other-lab")
    with monkeypatch.context() as unknown:
        unknown.setenv("DEMO_AUTHOR_EMAIL", "nobody@example.com")
        with pytest.raises(DemoCorpusLoadError, match="ensure_demo_author"):
            load_demo_corpus(
                session, manifest_path=PREVIEW_MANIFEST, workspace_selector=workspace.slug
            )
    membership = WorkspaceMembership(workspace_id=workspace.id, user_id=author.id)
    for role, is_active in ((None, False), ("viewer", True), ("scientist", False)):
        if role is not None:
            membership.role_id = session.scalar(select(Role.id).where(Role.name == role))
            membership.is_active = is_active
            session.add(membership)
            session.commit()

        with pytest.raises(
            DemoCorpusLoadError, match=r"ensure_demo_author --workspace other-lab --credentials"
        ):
            load_demo_corpus(
                session, manifest_path=PREVIEW_MANIFEST, workspace_selector=workspace.slug
            )
    assert session.query(CorpusLoad).count() == 0


@pytest.mark.integration
def test_a_loader_failure_is_an_operator_error_not_a_traceback(session, monkeypatch, author):
    for failure, *shown in (
        (
            MetricCatalogNotReadyError({"od_600", "glucose_conc"}),
            "app.db.seeds.runner metrics",
            "global metric catalog is not ready for corpus measurements: glucose_conc, od_600",
        ),
        (
            RuntimeError("existing corpus ledger has a different expected run count"),
            "different expected run count",
        ),
    ):
        monkeypatch.setattr("app.db.load_demo_corpus.load_corpus", Mock(side_effect=failure))
        with pytest.raises(DemoCorpusLoadError) as error:
            load_demo_corpus(session, manifest_path=PREVIEW_MANIFEST, workspace_selector="demo-lab")
        assert all(text in str(error.value) for text in shown)


@pytest.mark.integration
def test_a_clean_dry_run_under_the_shipped_unit_plans_exits_zero_and_writes_nothing(
    session, monkeypatch, capsys, author, tmp_path
):
    for path in CANONICAL_UNIT_PLANS:
        adopt_canonical_units(
            session, read_canonical_unit_plan(path), actor="bootstrap plan test", apply=True
        )
        session.commit()
    storage_root = tmp_path / "retained"
    monkeypatch.setattr("app.db.corpus.loader.resolve_upload_storage_dir", lambda: storage_root)
    _patch_session(monkeypatch, session)

    code = main(["--manifest", str(PREVIEW_MANIFEST), "--workspace", "demo-lab", "--dry-run"])

    assert code == 0
    printed = capsys.readouterr().out
    assert "Validating demo corpus" in printed
    assert "validated company_history_preview" in printed
    for model in (Run, CorpusLoad, CorpusLoadItem, DataSource):
        assert session.query(model).count() == 0
    assert not storage_root.exists()


@pytest.mark.integration
def test_missing_gas_unit_refuses_before_replacing_workspace(session, demo_workspace, author):
    adopt_corpus_gas_units()
    metric = session.query(MeasurementType).filter_by(code="inlet_o2_percent").one()
    metric.default_unit_id = None
    session.commit()
    workspace_count = session.query(Workspace).count()

    with pytest.raises(
        DemoCorpusLoadError, match=r"inlet_o2_percent\. Apply the canonical unit plans first"
    ):
        load_demo_corpus(
            session,
            manifest_path=PREVIEW_MANIFEST,
            workspace_selector=demo_workspace.slug,
            replace=True,
        )

    assert demo_workspace.status == "active"
    assert session.query(Workspace).count() == workspace_count
    assert session.query(CorpusLoad).count() == 0
    assert session.query(Run).count() == 0


def test_the_summary_line_reports_the_corpus_identity():
    class _Summary:
        corpus_name = "company_history_1k"
        corpus_fingerprint = "a" * 64
        generator_revision = "v3-corpus-2"
        expected = 1000
        expected_measurements = 6227791
        created = 1000
        adopted = 0
        skipped = 0
        failed = 0

    line = _summary_line(_Summary(), dry_run=False)
    assert line.startswith("loaded company_history_1k:")
    assert "corpus_fingerprint=" + "a" * 64 in line
    assert _summary_line(_Summary(), dry_run=True).startswith("validated ")


def _patch_session(monkeypatch, db):
    monkeypatch.setattr("app.db.database.SessionLocal", lambda: db, raising=False)


@pytest.mark.integration
def test_the_corpus_credits_the_configured_author(session, tmp_path, monkeypatch):
    workspace = _seed_workspace(session, "demo-lab")
    author = _seed_demo_author(session, monkeypatch, workspace)
    summary = load_demo_corpus(
        session, manifest_path=_one_entry_manifest(tmp_path), workspace_selector=workspace.slug
    )
    assert (summary.created, summary.failed) == (1, 0)
    run = session.scalars(select(Run).where(Run.workspace_id == workspace.id)).one()
    events = session.scalars(select(RunEvent).where(RunEvent.run_id == run.id))
    assert {event.created_by for event in events} == {"fermPlot demo data"}
    jobs = session.scalars(
        select(IngestionJob)
        .join(DataSource, DataSource.id == IngestionJob.data_source_id)
        .where(DataSource.workspace_id == workspace.id)
    )
    assert {job.actor for job in jobs} == {"fermPlot demo data"}
    audits = session.scalars(select(AuditLog).where(AuditLog.workspace_id == workspace.id)).all()
    assert {(row.actor, row.principal_id) for row in audits} == {("fermPlot demo data", author.id)}
    assert any(row.target_type == "run" and row.target_id == str(run.id) for row in audits)
    ledger = session.scalars(
        select(CorpusLoad).where(CorpusLoad.workspace_id == workspace.id)
    ).one()
    assert ledger.actor_label == "fermPlot demo data"


@pytest.mark.integration
def test_ensure_demo_author_twice_keeps_one_account_membership_and_password(
    session, monkeypatch, tmp_path
):
    workspace = _workspace(session)
    workspace_id = workspace.id
    _patch_session(monkeypatch, session)
    monkeypatch.setenv("DEMO_AUTHOR_EMAIL", DEMO_AUTHOR_EMAIL)
    credentials = tmp_path / "credentials.json"
    args = ["--workspace", workspace.slug, "--credentials", str(credentials)]
    assert ensure_author(args) == 0
    login = json.loads(credentials.read_text())
    assert ensure_author(args) == 0

    user = session.scalars(select(User).where(User.email == DEMO_AUTHOR_EMAIL)).one()
    assert user.display_name == "fermPlot demo data"
    assert user.is_active and verify_password(login["password"], user.password_hash)
    assert login["email"] == user.email and json.loads(credentials.read_text()) == login
    assert credentials.stat().st_mode & 0o777 == 0o600
    assert session.scalar(select(UserRole).where(UserRole.user_id == user.id)) is None
    membership = session.scalars(
        select(WorkspaceMembership).where(WorkspaceMembership.user_id == user.id)
    ).one()
    assert membership.is_active and membership.workspace_id == workspace_id
    assert session.get_one(Role, membership.role_id).name == "scientist"
    audits = session.scalars(select(AuditLog).where(AuditLog.target_id == str(user.id))).all()
    assert [(row.actor, row.principal_id) for row in audits if row.action == "create"] == [
        ("ensure_demo_author", None)
    ]
    assert [
        row.after_json["role"]
        for row in audits
        if row.after_json.get("event") == "membership_assigned"
    ] == ["scientist"]


@pytest.mark.integration
def test_ensure_demo_author_leaves_no_credentials_when_commit_fails(
    session, monkeypatch, tmp_path, capsys
):
    workspace = _workspace(session)
    _patch_session(monkeypatch, session)
    monkeypatch.setenv("DEMO_AUTHOR_EMAIL", DEMO_AUTHOR_EMAIL)
    monkeypatch.setattr(session, "commit", Mock(side_effect=OSError("commit failed")))
    credentials = tmp_path / "credentials.json"

    with pytest.raises(SystemExit) as error:
        ensure_author(["--workspace", workspace.slug, "--credentials", str(credentials)])

    assert error.value.code == 2
    assert "commit failed" in capsys.readouterr().err
    assert not credentials.exists()
    assert session.scalar(select(User).where(User.email == DEMO_AUTHOR_EMAIL)) is None


@pytest.mark.integration
def test_main_exits_one_and_says_the_ledger_resumes_when_entries_fail(
    session, monkeypatch, capsys, author
):
    class _Summary:
        corpus_name = "company_history_preview"
        corpus_fingerprint = "b" * 64
        generator_revision = "v3-corpus-2"
        expected = 12
        expected_measurements = 94899
        created = 11
        adopted = 0
        skipped = 0
        failed = 1
        errors = ("company_history_preview:0007: ingestion failed",)
        warnings = ()

    monkeypatch.setattr("app.db.load_demo_corpus.load_corpus", lambda *args, **kwargs: _Summary())
    _patch_session(monkeypatch, session)
    code = main(
        [
            "--manifest",
            str(PREVIEW_MANIFEST),
            "--workspace",
            "demo-lab",
        ]
    )
    assert code == 1
    captured = capsys.readouterr()
    assert "resumable" in captured.err
    assert "0007" in captured.err


@pytest.mark.integration
def test_main_reports_a_rejected_source_marker_once(session, monkeypatch, capsys, tmp_path, author):
    adopt_corpus_gas_units()
    _patch_session(monkeypatch, session)
    directory = tmp_path / str(uuid4())
    directory.mkdir()
    (directory / ".fermplot-source.json").write_text("broken marker")
    monkeypatch.setattr("app.db.corpus.loader.resolve_upload_storage_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "app.db.corpus.loader._load_entry", Mock(side_effect=RuntimeError("entry failed"))
    )

    code = main(["--manifest", str(PREVIEW_MANIFEST), "--workspace", "demo-lab", "--limit", "1"])

    assert code == 1
    assert directory.is_dir()
    output = capsys.readouterr().err
    assert str(directory) in output
    assert output.count("broken marker") == 1
    assert "Expecting value" in output
