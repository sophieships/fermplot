"""Confirmed demo reset: its locks, its refusals and the files it removes."""

from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.corpus.workspace_lock import workspace_corpus_lock
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    Run,
    RunTemplate,
    ScientificInputManifest,
    UploadedFile,
    Vessel,
    Workspace,
)
from app.services import retained_storage
from app.services.retained_storage import RetainedStorageError, retained_file_exclusion
from scripts.synth_data.demo_reset import (
    _workspace_orphan_directories,
    reset_workspace,
)
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import (
    _plate,
    _split,
    _staged,
)
from tests.source_file_split_fixtures import (
    splitting as splitting,
)


def test_orphan_marker_must_match_its_directory(tmp_path):
    workspace_id = uuid4()
    directory = tmp_path / str(uuid4())
    directory.mkdir()
    (directory / ".fermplot-source.json").write_text(
        json.dumps(
            {
                "workspace_id": str(workspace_id),
                "data_source_id": str(uuid4()),
            }
        )
    )

    assert _workspace_orphan_directories(tmp_path, workspace_id) == set()


@pytest.mark.integration
def test_reset_waits_for_active_workspace_corpus_lock(requires_postgres):
    engine = create_engine(os.environ["DATABASE_URL"])
    session_factory = sessionmaker(bind=engine)
    owner = session_factory()
    workspace = Workspace(slug="serialized-reset", name="Serialized", status="active")
    owner.add(workspace)
    owner.commit()
    target = SimpleNamespace(id=workspace.id, slug=workspace.slug)
    started = threading.Event()

    def inventory_after_lock():
        worker = session_factory()
        try:
            started.set()
            return reset_workspace(
                worker,
                workspace=target,
                confirmation=None,
                dry_run=True,
            )
        finally:
            worker.close()

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            with workspace_corpus_lock(owner, workspace.id):
                future = executor.submit(inventory_after_lock)
                assert started.wait(timeout=1)
                time.sleep(0.1)
                assert not future.done()
            assert future.result(timeout=2).workspace_id == target.id
    finally:
        owner.close()
        engine.dispose()


@pytest.mark.integration
def test_reset_holds_volume_exclusion_while_it_checks_evidence_before_any_delete(
    guarded_database, tmp_path, monkeypatch
):
    monkeypatch.setattr(retained_storage, "LOCK_WAIT_SECONDS", 0.015)
    storage_root = tmp_path / "retained"

    def refuse(db, *, workspace_id):
        with pytest.raises(RetainedStorageError, match="busy"):
            with retained_file_exclusion(storage_root):
                pytest.fail("evidence check must run under the whole-volume exclusion")
        raise RetainedStorageError("retained_evidence_pinned")

    monkeypatch.setattr("scripts.synth_data.demo_reset.assert_no_retained_evidence", refuse)
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            workspace = Workspace(id=uuid4(), slug="pinned", name="Pinned")
            db.add(workspace)
            db.flush()
            run = Run(workspace_id=workspace.id, name="Kept run", status="completed")
            db.add(run)
            db.commit()
            with pytest.raises(RetainedStorageError, match="evidence_pinned"):
                reset_workspace(
                    db, workspace=workspace, confirmation="RESET pinned", storage_root=storage_root
                )
            assert db.scalars(select(Run.id).where(Run.workspace_id == workspace.id)).all() == [
                run.id
            ]
    finally:
        engine.dispose()

    with retained_file_exclusion(storage_root):
        pass


@pytest.mark.integration
def test_reset_refuses_a_workspace_whose_runs_pin_retained_evidence(requires_postgres, tmp_path):
    engine = create_engine(os.environ["DATABASE_URL"])
    db = sessionmaker(bind=engine)()
    try:
        workspace = Workspace(slug="retained-reset", name="Retained", status="active")
        db.add(workspace)
        db.flush()
        run = Run(id=uuid4(), workspace_id=workspace.id, name="Pinned run")
        db.add(run)
        db.flush()
        manifest = ScientificInputManifest(
            id=uuid4(),
            workspace_id=workspace.id,
            run_id=run.id,
            schema_version=1,
            root_sha256="b" * 64,
            context={},
            observed_count=0,
            chunk_count=0,
            chunk_bytes=0,
            source_count=0,
        )
        db.add(manifest)
        db.flush()
        execution = AnalysisRun(
            id=uuid4(),
            workspace_id=workspace.id,
            run_id=run.id,
            input_manifest_id=manifest.id,
            analysis_type="scientific_scalar",
            method_version="min:v1",
            status="completed",
        )
        db.add(execution)
        db.flush()
        db.add(
            AnalysisResult(
                id=uuid4(),
                analysis_run_id=execution.id,
                result_type="scientific_scalar",
                scalar_outputs={"outcome": "missing"},
            )
        )
        db.commit()

        with pytest.raises(RetainedStorageError, match="evidence_pinned"):
            reset_workspace(
                db,
                workspace=workspace,
                confirmation=f"RESET {workspace.slug}",
                storage_root=tmp_path / "retained",
            )
        db.rollback()

        assert db.query(Run).filter(Run.workspace_id == workspace.id).count() == 1
        assert db.query(AnalysisRun).filter(AnalysisRun.workspace_id == workspace.id).count() == 1
        dry_run = reset_workspace(
            db,
            workspace=workspace,
            confirmation=None,
            dry_run=True,
            storage_root=tmp_path / "retained",
        )
        assert dry_run.counts["analysis_runs"] == 1
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_reset_removes_a_split_uploads_original_and_no_other_workspaces_file(
    planning, splitting, api_client, principal_factory, tmp_path
):
    _, engine, developer = planning
    company = principal_factory(
        "scientist",
        id=COMPANY_SCIENTIST_USER_ID,
        display_name="Company Scientist",
        principal_type="user",
        roles=["scientist"],
        workspace_id=COMPANY_HISTORY_ID,
        workspace_slug="fictional-company-history",
        workspace_name="Company",
    )
    originals = {}
    for principal, wells in ((company, ["B01", "B02"]), (developer, ["A01", "A02"])):
        client = api_client(principal=principal)
        staged_id = _staged(client, _plate(wells))
        rows = [{"series": well, "new_run_name": f"Plate {well}"} for well in wells]
        split = _split(client, staged_id, rows)
        assert split.status_code == 202, split.text
        with Session(engine) as db:
            originals[principal.active_workspace.id] = (
                tmp_path / db.get_one(UploadedFile, UUID(staged_id)).file_path
            )
    other = originals[COMPANY_HISTORY_ID]
    other_bytes = other.read_bytes()
    assert originals[DEVELOPMENT_SANDBOX_ID].is_file()

    with Session(engine) as db:
        workspace = db.get_one(Workspace, DEVELOPMENT_SANDBOX_ID)
        vessel = Vessel(
            workspace_id=workspace.id,
            name="Bench",
            total_volume_l=3,
            tank_diameter_m=0.13,
            impeller_type="rushton_turbine",
            impeller_count=1,
            impeller_diameter_m=0.06,
            baffle_count=4,
            sparger_type="ring",
        )
        db.add(vessel)
        db.flush()
        db.add(RunTemplate(workspace_id=workspace.id, vessel_id=vessel.id, name="Bench", setup={}))
        db.commit()
        dry = reset_workspace(db, workspace=workspace, confirmation=None, dry_run=True)
        assert dry.counts["run_templates"] == 1
        inventory = reset_workspace(
            db, workspace=workspace, confirmation=f"RESET {workspace.slug}", storage_root=tmp_path
        )

        assert (
            db.scalar(select(RunTemplate.id).where(RunTemplate.workspace_id == workspace.id))
            is None
        )
        assert db.scalar(select(Vessel.id).where(Vessel.workspace_id == workspace.id)) is None
    assert inventory.counts["run_templates"] == 1
    assert inventory.counts["data_sources"] == 2
    assert inventory.cleanup_errors == []
    assert not originals[DEVELOPMENT_SANDBOX_ID].exists()
    assert other.read_bytes() == other_bytes
