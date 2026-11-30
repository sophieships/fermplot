"""Shared seed, client and execution accounting for contract lanes."""

import json
import shutil

import pytest
from sqlalchemy import create_engine

from app.db.test_database import copy_test_database, drop_disposable_databases
from tests.artifact_fixtures import (
    Study,
    build_study,
    prepare_artifact_study,
    seed_series_catalogue,
    series_actor,
    series_environment,
)
from tests.contract_conformance._harness import EXECUTED, identifier_choices
from tests.contract_conformance._harness import authed_client as build_client

# A study takes seconds to build through the API on a loaded runner, and every case only
# reads or adds to it, so each worker builds it once and later cases restore a database
# snapshot and file copy of the built state.
SNAPSHOTS = {}


def _built(name, database, tmp_path, tmp_path_factory, engine, build):
    from app.db.database import engine as app_engine

    snapshot = database.for_sibling_database(f"{database.target.database}_{name}")
    if name in SNAPSHOTS:
        app_engine.dispose()
        engine.dispose()
        copy_test_database(target=database, source=snapshot)
        shutil.copytree(SNAPSHOTS[name]["files"], tmp_path, dirs_exist_ok=True)
        return SNAPSHOTS[name]["state"]
    state = build()
    app_engine.dispose()
    engine.dispose()
    copy_test_database(target=snapshot, source=database)
    files = tmp_path_factory.mktemp(f"{name}-snapshot")
    shutil.copytree(tmp_path, files, dirs_exist_ok=True)
    SNAPSHOTS[name] = {"database": database, "snapshot": snapshot, "files": files, "state": state}
    return state


@pytest.fixture
def series_study(
    guarded_database, monkeypatch, tmp_path, tmp_path_factory, api_client, principal_factory
):
    series_environment(monkeypatch)
    actor = series_actor(principal_factory)
    client = api_client(principal=actor)
    engine = create_engine(guarded_database.database_url)

    def build():
        study = build_study(client, engine, actor, seed_series_catalogue(engine), tmp_path)
        return {
            "catalogue": study.catalogue,
            "experiment_id": study.experiment_id,
            "run_ids": study.run_ids,
        }

    try:
        state = _built("series", guarded_database, tmp_path, tmp_path_factory, engine, build)
        yield Study(client, engine, actor, **state)
    finally:
        engine.dispose()


@pytest.fixture
def artifact_study(series_study, guarded_database, tmp_path, tmp_path_factory):
    def build():
        return {"response_id": prepare_artifact_study(series_study, tmp_path).response_id}

    state = _built(
        "artifact", guarded_database, tmp_path, tmp_path_factory, series_study.engine, build
    )
    series_study.response_id = state["response_id"]
    return series_study


@pytest.fixture
def authed_client(api_client):
    def build(study, principal=None):
        return build_client(api_client, study, principal)

    return build


@pytest.fixture
def ids():
    return identifier_choices


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(
        f"Conformance executed: {len(EXECUTED)} operations; {sum(EXECUTED.values())} requests"
    )
    terminalreporter.write_line(json.dumps(dict(sorted(EXECUTED.items()))))


def pytest_sessionfinish(session):
    for saved in SNAPSHOTS.values():
        drop_disposable_databases(saved["database"], [saved["snapshot"].target.database])
    if hasattr(session.config, "workeroutput"):
        session.config.workeroutput["conformance_counts"] = dict(EXECUTED)


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node):
    # A crashed worker has no workeroutput; raising here would hide xdist's crash report.
    EXECUTED.update(getattr(node, "workeroutput", {}).get("conformance_counts", {}))
