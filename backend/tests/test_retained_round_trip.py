"""The documented backup bundle restores into a fresh test database, and a bad bundle refuses."""

import json
import re
import shutil
import subprocess
import sys

import psycopg
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db import retained_backup, retained_restore
from app.db.database import engine
from app.db.test_database import drop_disposable_databases
from app.models.domain import RetainedStorageCapacity, StagedSourceFile
from app.schemas.retained_storage_configuration import RestoreBindingPlan
from app.services.retained_backup import RetainedBackupError
from app.services.retained_restore import RetainedRestoreError
from app.services.retained_storage_operations import document_digest
from tests.upload_fixtures import PLAIN_CSV, _stage, _upload_capacity
from tests.unit_resolution_support import prepare_ingest_env

pytestmark = pytest.mark.integration


def _major(tool: str) -> int:
    found = shutil.which(tool)
    if found is None:
        return 0
    reported = subprocess.run([found, "--version"], capture_output=True, text=True, check=True)
    return int(re.search(r"\(PostgreSQL\) (\d+)", reported.stdout).group(1))


@pytest.fixture
def source(guarded_database, client, monkeypatch, tmp_path):
    with engine.connect() as connection:
        server = connection.execute(text("SHOW server_version_num")).scalar_one()
    if min(_major("pg_dump"), _major("pg_restore")) < int(server) // 10000:
        pytest.skip("pg_dump and pg_restore at the server's major version are not on PATH")
    root = tmp_path / "source" / "uploads"
    root.mkdir(parents=True)
    headers = {"X-Api-Key": prepare_ingest_env(monkeypatch, root)}
    _upload_capacity(engine, root)
    staged = _stage(client, headers)
    assert staged.status_code == 201, staged.text
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(root))
    destination = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_restore"
    )
    drop_disposable_databases(guarded_database, [destination.target.database])
    try:
        yield staged.json()["result"]["id"], destination
    finally:
        drop_disposable_databases(guarded_database, [destination.target.database])


def _main(cli, monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", [cli.__name__, *map(str, argv)])
    return cli.main()


def _backup(monkeypatch, bundle):
    return _main(retained_backup, monkeypatch, "--output", bundle, "--window-seconds", 600)


def _restore(monkeypatch, destination, *argv):
    monkeypatch.setenv("TEST_DATABASE_URL", destination.database_url)
    monkeypatch.setenv("TEST_MIGRATION_DATABASE_URL", destination.migration_database_url)
    return _main(retained_restore, monkeypatch, *argv)


def _reviewed_binding(monkeypatch, destination, bundle, root, tmp_path):
    measured = tmp_path / "measurement"
    _restore(
        monkeypatch,
        destination,
        "--bundle",
        bundle,
        "--destination-root",
        root,
        "--measure-destination",
        "--output",
        measured,
    )
    template = json.loads((measured / "binding-template.json").read_text())
    template.update(minimum_free_bytes=0, rationale="Synthetic round trip")
    plan = RestoreBindingPlan.model_validate_json(json.dumps(template))
    binding = tmp_path / "binding.json"
    binding.write_text(plan.model_dump_json())
    return binding, document_digest(plan)


def _restore_args(bundle, root, binding, digest, *extra):
    return (
        "--bundle",
        bundle,
        "--destination-root",
        root,
        "--binding",
        binding,
        "--expected-digest",
        digest,
        "--actor",
        "Synthetic operator",
        "--reason",
        "Round trip",
        "--window-seconds",
        600,
        *extra,
    )


def _exists(destination) -> bool:
    url = make_url(destination.migration_database_url).set(
        drivername="postgresql", database="postgres"
    )
    with psycopg.connect(url.render_as_string(hide_password=False)) as admin:
        return (
            admin.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (destination.target.database,)
            ).fetchone()
            is not None
        )


def _restored(destination, model):
    restored = create_engine(destination.database_url)
    try:
        with Session(restored) as db:
            return db.scalars(select(model)).all()
    finally:
        restored.dispose()


def test_a_backup_bundle_restores_the_snapshot_and_its_files_into_a_fresh_database(
    source, monkeypatch, tmp_path, capsys
):
    staged_id, destination = source
    bundle = tmp_path / "bundle"
    assert _backup(monkeypatch, bundle) == 0
    manifest = json.loads(capsys.readouterr().out)
    assert manifest["files"]["count"] == 1
    root = tmp_path / "destination" / "uploads"
    binding, digest = _reviewed_binding(monkeypatch, destination, bundle, root, tmp_path)
    report_path = tmp_path / "restore-report.json"

    assert (
        _restore(
            monkeypatch,
            destination,
            *_restore_args(bundle, root, binding, digest, "--report", report_path),
        )
        == 0
    )

    report = json.loads(report_path.read_text())
    assert report["backup_id"] == manifest["backup_id"]
    assert report["files"] == {"count": 1, "bytes": len(PLAIN_CSV)}
    assert report["capacity_binding"] is not None
    assert (root / f"{staged_id}_staged").read_bytes() == PLAIN_CSV
    assert [str(row.id) for row in _restored(destination, StagedSourceFile)] == [staged_id]
    (capacity,) = _restored(destination, RetainedStorageCapacity)
    assert capacity.volume_device == root.stat().st_dev
    assert capacity.measurement_digest == digest


def test_a_damaged_bundle_refuses_to_restore(source, monkeypatch, tmp_path):
    staged_id, destination = source
    bundle = tmp_path / "bundle"
    assert _backup(monkeypatch, bundle) == 0
    root = tmp_path / "destination" / "uploads"
    binding, digest = _reviewed_binding(monkeypatch, destination, bundle, root, tmp_path)

    unbound = _restore_args(bundle, root, binding, digest)
    unbound = unbound[:4] + unbound[8:]
    with pytest.raises(RetainedRestoreError, match="binding plan is required"):
        _restore(monkeypatch, destination, *unbound)
    assert not _exists(destination)

    damaged = tmp_path / "damaged"
    shutil.copytree(bundle, damaged)
    with (damaged / "database.dump").open("ab") as dump:
        dump.write(b"x")
    with pytest.raises(RetainedBackupError, match="database.dump differs"):
        _restore(monkeypatch, destination, *_restore_args(damaged, root, binding, digest))
    assert not _exists(destination)

    corrupt = tmp_path / "corrupt"
    shutil.copytree(bundle, corrupt)
    (corrupt / "files" / f"{staged_id}_staged").write_bytes(PLAIN_CSV.upper())
    with pytest.raises(RetainedBackupError, match="digest differs"):
        _restore(monkeypatch, destination, *_restore_args(corrupt, root, binding, digest))
    assert _restored(destination, RetainedStorageCapacity) == []

    shutil.rmtree(tmp_path / "destination")
    with pytest.raises(RetainedRestoreError, match="already exists"):
        _restore(monkeypatch, destination, *_restore_args(bundle, root, binding, digest))
