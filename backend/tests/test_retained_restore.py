"""Fresh-target restore: reviewed TOC omission, exact context comparison and guarded targets."""

import hashlib
import sys
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url

from app.db import retained_restore as cli
from app.db.retained_restore import (
    _fresh_destination_root,
    database_address,
    docker_restore_client,
)
from app.db.test_database import TestDatabaseSafetyError
from app.services.retained_backup import (
    CopiedFile,
    RetainedBackupError,
    publish_bundle,
    write_file_inventory,
)
from app.services.retained_restore import (
    RetainedRestoreError,
    compare_restored_context,
    derive_restore_list,
    list_command,
    restore_command,
    restore_files,
)

OWNER_URL = make_url("postgresql+psycopg://fermplot:secret@localhost:5532/fermplot_test_fs")
LISTING = """;
; Archive created at 2026-09-05 12:00:00 UTC
;
215; 1259 16400 TABLE public retained_storage_capacity fermplot
216; 1259 16410 TABLE public scientific_storage_reservations fermplot
3400; 0 16400 TABLE DATA public retained_storage_capacity fermplot
3401; 0 16410 TABLE DATA public scientific_storage_reservations fermplot
3402; 0 16420 TABLE DATA public alembic_version fermplot
"""


def test_restore_list_omits_exactly_the_capacity_data_entry():
    derived = derive_restore_list(LISTING)

    lines = derived.splitlines()
    assert ";3400; 0 16400 TABLE DATA public retained_storage_capacity fermplot" in lines
    assert "215; 1259 16400 TABLE public retained_storage_capacity fermplot" in lines
    assert "3401; 0 16410 TABLE DATA public scientific_storage_reservations fermplot" in lines
    assert "3402; 0 16420 TABLE DATA public alembic_version fermplot" in lines
    assert len(lines) == len(LISTING.splitlines())


@pytest.mark.parametrize(
    ("listing", "found"),
    [
        (
            LISTING.replace(
                "3400; 0 16400 TABLE DATA public retained_storage_capacity fermplot\n", ""
            ),
            0,
        ),
        (LISTING + "3403; 0 16400 TABLE DATA public retained_storage_capacity other\n", 2),
    ],
)
def test_restore_list_refuses_any_other_capacity_entry_count(listing, found):
    with pytest.raises(RetainedRestoreError, match=f"found {found}"):
        derive_restore_list(listing)


def test_restore_commands_keep_triggers_and_hide_the_password():
    command = restore_command(
        OWNER_URL, dump_path="/bundle/database.dump", list_path="/l/restore.list"
    )

    assert command == [
        "pg_restore",
        "--no-owner",
        "--exit-on-error",
        "--single-transaction",
        "--use-list=/l/restore.list",
        "--dbname",
        "postgresql://fermplot@localhost:5532/fermplot_test_fs",
        "/bundle/database.dump",
    ]
    assert "--disable-triggers" not in command
    assert list_command("/bundle/database.dump") == [
        "pg_restore",
        "--list",
        "/bundle/database.dump",
    ]


def test_docker_restore_client_mounts_the_bundle_read_only_and_checks_the_translation(tmp_path):
    client, url, dump_path, list_path = docker_restore_client(
        image="postgres:16-alpine",
        network="fermplot_network",
        bundle=tmp_path / "bundle",
        list_dir=tmp_path / "list",
        database_url=OWNER_URL,
        container_url=make_url("postgresql://fermplot@db:5432/fermplot_test_fs"),
    )

    assert f"{tmp_path / 'bundle'}:/bundle:ro" in client
    assert (url.host, url.password) == ("db", "secret")
    assert (dump_path, list_path) == ("/bundle/database.dump", "/restore-list/restore.list")
    with pytest.raises(ValueError, match="same database and role"):
        docker_restore_client(
            image="postgres:16-alpine",
            network="fermplot_network",
            bundle=tmp_path,
            list_dir=tmp_path,
            database_url=OWNER_URL,
            container_url=make_url("postgresql://other@db:5432/fermplot_test_fs"),
        )


def _context(**overrides):
    context = {
        "capacity": None,
        "schema_revision": "retained_inputs_20260905_01",
        "catalogue_epoch": 3,
        "catalogue_fingerprint": "f" * 64,
        "counts": {"blobs": 1, "manifests": 1},
        "reservations": {"published": {"count": 1, "remaining_bytes": 0}},
        "budgets": [],
    }
    context.update(overrides)
    return context


def test_restored_context_must_match_the_source_except_the_absent_capacity_row():
    source = _context(
        capacity={"volume_device": 7, "minimum_free_bytes": 1, "reserved_bytes": 0}
    )

    compare_restored_context(_context(), source)
    with pytest.raises(RetainedRestoreError, match="refusing to relabel"):
        compare_restored_context(_context(capacity={"volume_device": 9}), source)
    with pytest.raises(RetainedRestoreError, match="counts differs"):
        compare_restored_context(_context(counts={"blobs": 0, "manifests": 1}), source)


def _bundle(tmp_path, payload=b"Time,Probe\n0,1\n"):
    staging = tmp_path / ".bundle.staging"
    (staging / "files" / "s").mkdir(parents=True)
    (staging / "files" / "s" / "run.csv").write_bytes(payload)
    (staging / "database.dump").write_bytes(b"PGDMP synthetic")
    copied = [
        CopiedFile(
            "s/run.csv", "original_upload", hashlib.sha256(payload).hexdigest(), len(payload), None
        )
    ]
    digest, lines = write_file_inventory(copied, staging / "files.jsonl")
    output = tmp_path / "bundle"
    publish_bundle(
        staging,
        output,
        backup_id=uuid4(),
        started_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
        context=_context(),
        storage_root=tmp_path / "source-root",
        source_address="localhost:5532/fermplot_test_fs",
        exclusion_held=True,
        copied=copied,
        unavailable=[],
        inventory_digest=digest,
        inventory_lines=lines,
    )
    return output


def test_restored_files_are_reverified_against_the_inventory(tmp_path):
    bundle = _bundle(tmp_path)
    destination = tmp_path / "restored-root"

    copied = restore_files(bundle, destination)

    assert [item.key for item in copied] == ["s/run.csv"]
    assert (destination / "s" / "run.csv").read_bytes() == b"Time,Probe\n0,1\n"
    (bundle / "files" / "s" / "run.csv").write_bytes(b"corrupted")
    with pytest.raises(RetainedBackupError, match="digest differs"):
        restore_files(bundle, tmp_path / "other-root")


def test_destination_root_must_be_new_and_not_the_source_root(tmp_path):
    with pytest.raises(RetainedRestoreError, match="source root"):
        _fresh_destination_root(tmp_path / "src", str((tmp_path / "src").absolute()))
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "left-over").write_bytes(b"x")
    with pytest.raises(RetainedRestoreError, match="new or empty"):
        _fresh_destination_root(occupied, "/elsewhere")
    fresh = _fresh_destination_root(tmp_path / "fresh", "/elsewhere")
    assert fresh.is_dir() and not any(fresh.iterdir())


def test_cli_only_restores_into_the_validated_test_database(monkeypatch, tmp_path):
    for name in ("TEST_DATABASE_URL", "TEST_MIGRATION_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "retained_restore",
            "--bundle",
            str(tmp_path),
            "--destination-root",
            str(tmp_path / "root"),
            "--actor",
            "operator",
            "--reason",
            "synthetic",
        ],
    )
    monkeypatch.setattr(cli, "restore_bundle", lambda *args, **kwargs: pytest.fail("restored"))

    with pytest.raises(TestDatabaseSafetyError):
        cli.main()
    assert database_address(OWNER_URL) == "localhost:5532/fermplot_test_fs"
