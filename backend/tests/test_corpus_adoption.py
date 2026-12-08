"""A second corpus adopts the run under a shared key only when that run came from the same entry."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.corpus.loader import load_corpus, read_manifest
from app.models.domain import CorpusLoad, CorpusLoadItem, Run
from tests.corpus_loader_fixtures import _one_entry_manifest, _seed_workspace, _source_kinds

pytestmark = pytest.mark.integration


@pytest.fixture
def database(guarded_database):
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            yield db
    finally:
        engine.dispose()


def _load(db, manifest_path, workspace, tmp_path):
    return load_corpus(
        db,
        manifest_path,
        workspace=workspace,
        actor="acceptance-test",
        storage_root=tmp_path / "retained",
    )


def _shifted_last(items: list[dict], hours_field: str) -> list[dict]:
    return [*items[:-1], {**items[-1], hours_field: items[-1][hours_field] + 2.0}]


@pytest.mark.parametrize(("first_name", "second_name"), [("preview", "full"), ("full", "preview")])
def test_second_corpus_adopts_matching_stable_key(database, tmp_path, first_name, second_name):
    workspace = _seed_workspace(database, f"adoption-{first_name}")
    first_manifest = _one_entry_manifest(tmp_path / first_name, corpus_name=first_name)
    second_manifest = _one_entry_manifest(tmp_path / second_name, corpus_name=second_name)

    first = _load(database, first_manifest, workspace, tmp_path)
    created_revision = database.query(Run).one().data_revision
    second = _load(database, second_manifest, workspace, tmp_path)

    assert first.created == 1
    assert second.adopted == 1
    assert database.query(Run).count() == 1
    assert database.query(CorpusLoad).count() == 2
    assert {item.disposition for item in database.query(CorpusLoadItem).all()} == {
        "created",
        "adopted",
    }
    run = database.query(Run).one()
    assert run.run_metadata["corpus_name"] == first_name
    assert run.data_revision == created_revision


def test_changed_artifact_under_stable_key_is_rejected(database, tmp_path):
    workspace = _seed_workspace(database, "checksum-conflict")
    original = _one_entry_manifest(tmp_path / "original", corpus_name="original")
    changed = _one_entry_manifest(tmp_path / "changed", corpus_name="changed", appended_newlines=1)
    _load(database, original, workspace, tmp_path)

    conflict = _load(database, changed, workspace, tmp_path)

    assert conflict.failed == 1
    assert "changed CSV checksum" in conflict.errors[0]
    assert database.query(Run).count() == 1
    assert _source_kinds(database) == ["assay", "timeseries"]


@pytest.mark.parametrize(
    ("field", "changed_value"),
    [
        ("events", lambda entry: _shifted_last(entry["events"], "time_hours")),
        ("phases", lambda entry: _shifted_last(entry["phases"], "end_time_hours")),
        ("run_start_day", lambda entry: entry["run_start_day"] + 3),
        ("site", lambda entry: "Elsewhere"),
    ],
    ids=["events", "phases", "run_start_day", "site"],
)
def test_changed_run_field_under_stable_key_is_refused(database, tmp_path, field, changed_value):
    workspace = _seed_workspace(database, f"changed-{field}".replace("_", "-"))
    original = _one_entry_manifest(tmp_path / "original", corpus_name="original")
    entry = read_manifest(original)[0]
    changed = _one_entry_manifest(
        tmp_path / "changed", corpus_name="changed", changes={field: changed_value(entry)}
    )
    _load(database, original, workspace, tmp_path)

    conflict = _load(database, changed, workspace, tmp_path)

    key = entry["corpus_run_key"]
    assert (conflict.adopted, conflict.failed) == (0, 1)
    assert conflict.errors == [f"{key}: changed {field} under corpus key {key}"]
    ledger = database.query(CorpusLoad).filter_by(corpus_name="changed").one()
    assert (ledger.status, ledger.completed_at) == ("failed", None)
    item = database.query(CorpusLoadItem).filter_by(corpus_load_id=ledger.id).one()
    assert (item.status, item.disposition, item.run_id) == ("failed", None, None)
    assert database.query(Run).count() == 1
