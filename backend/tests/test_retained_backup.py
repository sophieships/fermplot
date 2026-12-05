"""Retained backup bundles: admitted scope, verified copies, one deadline and durable completion."""

import errno
import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url

from app.db import retained_backup as cli
from app.db.retained_backup import deadline_checkpoint, docker_client, run_bounded
from app.services import retained_backup as service
from app.services.retained_backup import (
    CopiedFile,
    RequiredFile,
    RetainedBackupError,
    _claim,
    admit_bundle_scope,
    copy_required_files,
    copy_verified,
    dump_command,
    iterate_inventory,
    publish_bundle,
    read_bundle_manifest,
    write_file_inventory,
)

DATABASE_URL = make_url("postgresql+psycopg://fermplot:secret@localhost:5532/fermplot_test_fs")
NEVER = lambda: None  # noqa: E731
FAR = monotonic() + 3600


def _sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _required(key, payload=None, *, role="chunk", required=True, digest=True):
    return RequiredFile(
        key=key,
        role=role,
        expected_sha256=_sha(payload) if payload is not None and digest else None,
        expected_bytes=len(payload) if payload is not None and digest else None,
        required=required,
    )


def _late():
    raise RetainedBackupError("retained_backup_deadline")


def test_bundle_scope_is_admitted_against_explicit_bounds_before_materialising():
    db = MagicMock()
    db.execute.return_value.scalar_one.side_effect = [10, 5, 2, 4, 1, 100, 20, 4096]
    admitted = admit_bundle_scope(db)
    assert admitted["projected_files"] == 10 + 5 + 3 * 2 + 4

    db.execute.return_value.scalar_one.side_effect = [
        service.MAX_BUNDLE_FILES,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
    ]
    with pytest.raises(RetainedBackupError, match="too_many_files"):
        admit_bundle_scope(db)
    db.execute.return_value.scalar_one.side_effect = [
        0,
        0,
        0,
        0,
        0,
        1,
        1,
        service.MAX_CATALOGUE_BYTES + 1,
    ]
    with pytest.raises(RetainedBackupError, match="catalogue_too_large"):
        admit_bundle_scope(db)


def test_claims_merge_by_key_and_refuse_disagreeing_evidence():
    files = {}
    _claim(files, RequiredFile("a/x.csv", "original_upload", None, 4, False))
    _claim(files, RequiredFile("a/x.csv", "original_upload", "b" * 64, None, True))

    merged = files["a/x.csv"]
    assert (merged.expected_sha256, merged.expected_bytes, merged.required) == ("b" * 64, 4, True)
    with pytest.raises(RetainedBackupError, match="disagrees about expected_sha256"):
        _claim(files, RequiredFile("a/x.csv", "original_upload", "c" * 64, 4, True))


def test_copy_verifies_digest_and_length_and_refuses_symlinks(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    payload = b"Time,Probe\n0,1\n"
    (root / "s").mkdir()
    (root / "s" / "run.csv").write_bytes(payload)
    staging = tmp_path / "staging"

    copied = copy_verified(
        root / "s" / "run.csv",
        staging / "files" / "s" / "run.csv",
        _required("s/run.csv", payload),
        checkpoint=NEVER,
    )

    assert (copied.sha256, copied.bytes) == (_sha(payload), len(payload))
    assert (staging / "files" / "s" / "run.csv").read_bytes() == payload
    assert not list((staging / "files" / "s").glob(".copying-*"))
    with pytest.raises(RetainedBackupError, match="digest differs"):
        copy_verified(
            root / "s" / "run.csv",
            staging / "other.csv",
            _required("s/run.csv", b"x"),
            checkpoint=NEVER,
        )
    (root / "link.csv").symlink_to(root / "s" / "run.csv")
    with pytest.raises(OSError, match=r"link\.csv") as error:
        copy_verified(
            root / "link.csv", staging / "link.csv", _required("link.csv"), checkpoint=NEVER
        )
    assert error.value.errno == errno.ELOOP


def test_a_passed_deadline_stops_a_copy_before_it_writes(tmp_path):
    (tmp_path / "root").mkdir()
    (tmp_path / "root" / "a.csv").write_bytes(b"a")

    with pytest.raises(RetainedBackupError, match="deadline"):
        copy_verified(
            tmp_path / "root" / "a.csv",
            tmp_path / "staging" / "a.csv",
            _required("a.csv"),
            checkpoint=_late,
        )
    assert not (tmp_path / "staging").exists()


def test_missing_required_file_fails_while_missing_unpinned_is_listed(tmp_path):
    root = tmp_path / "root"
    (root / "u").mkdir(parents=True)
    (root / "u" / "orig.csv").write_bytes(b"orig")
    files = [
        _required("u/orig.csv", b"orig", role="original_upload", required=False),
        _required("u/truth.json", role="synthetic_truth", required=False, digest=False),
    ]
    unavailable = []

    copied = list(
        copy_required_files(
            files,
            storage_root=root,
            staging=tmp_path / "s",
            unavailable=unavailable,
            checkpoint=NEVER,
        )
    )

    assert [item.key for item in copied] == ["u/orig.csv"]
    assert unavailable == ["u/truth.json"]
    with pytest.raises(RetainedBackupError, match="required retained file .* is missing"):
        list(
            copy_required_files(
                [_required(".scientific-inputs/w/ab/abc", b"chunk")],
                storage_root=root,
                staging=tmp_path / "s2",
                unavailable=[],
                checkpoint=NEVER,
            )
        )


def test_dump_command_pins_the_exported_snapshot_and_hides_the_password():
    command = dump_command(
        DATABASE_URL, snapshot="00000003-00000002-1", output="/bundle/database.dump"
    )

    assert command == [
        "pg_dump",
        "--format=custom",
        "--no-owner",
        "--snapshot=00000003-00000002-1",
        "--file=/bundle/database.dump",
        "--dbname",
        "postgresql://fermplot@localhost:5532/fermplot_test_fs",
    ]
    assert all("secret" not in argument for argument in command)
    with pytest.raises(ValueError, match="snapshot"):
        dump_command(DATABASE_URL, snapshot=" ", output="/x")


def test_docker_client_names_its_container_and_reaches_the_same_database(tmp_path):
    client, url = docker_client(
        "pg_dump",
        image="postgres:16-alpine",
        network="fermplot_network",
        container_name="fermplot-retained-dump-1",
        mounts=((tmp_path, "/bundle"),),
        database_url=DATABASE_URL,
        container_url=make_url("postgresql://fermplot@db:5432/fermplot_test_fs"),
    )

    assert client[:5] == ("docker", "run", "--rm", "--name", "fermplot-retained-dump-1")
    assert client[-2:] == ("postgres:16-alpine", "pg_dump")
    assert "PGPASSWORD" in client and "secret" not in " ".join(client)
    assert f"{tmp_path}:/bundle" in client
    assert (url.host, url.password) == ("db", "secret")
    with pytest.raises(ValueError, match="same database and role"):
        docker_client(
            "pg_dump",
            image="postgres:16-alpine",
            network="fermplot_network",
            container_name="x",
            mounts=(),
            database_url=DATABASE_URL,
            container_url=make_url("postgresql://fermplot@db:5432/fermplot"),
        )


def test_expired_deadline_terminates_the_client_process_and_stops_its_container(monkeypatch):
    stopped = []
    monkeypatch.setattr(cli, "stop_container", lambda name: stopped.append(name) or True)
    started = monotonic()

    with pytest.raises(RetainedBackupError, match="pid .* terminated .* stopped=True") as failure:
        run_bounded(
            ["sleep", "30"],
            password="secret",
            deadline=monotonic() + 0.3,
            error=RetainedBackupError,
            container_name="fermplot-retained-dump-test",
        )

    assert monotonic() - started < 5
    assert stopped == ["fermplot-retained-dump-test"]
    assert "returncode -15" in str(failure.value)
    with pytest.raises(RetainedBackupError, match="before the client tool started"):
        run_bounded(["true"], password="x", deadline=monotonic() - 1, error=RetainedBackupError)
    captured = run_bounded(
        ["echo", "toc"], password="x", deadline=FAR, error=RetainedBackupError, capture=True
    )
    assert captured == "toc\n"


def _staged_bundle(tmp_path):
    staging = tmp_path / ".bundle.staging"
    (staging / "files" / ".scientific-inputs" / "ws" / "ab").mkdir(parents=True)
    (staging / "files" / ".scientific-inputs" / "ws" / "ab" / "chunk").write_bytes(b"{}\n")
    (staging / "database.dump").write_bytes(b"PGDMP synthetic dump bytes")
    copied = [
        CopiedFile(".scientific-inputs/ws/ab/chunk", "chunk", _sha(b"{}\n"), 3, _sha(b"{}\n"))
    ]
    inventory = write_file_inventory(copied, staging / "files.jsonl", checkpoint=NEVER)
    return staging, inventory


def _publish(staging, output, inventory, *, checkpoint=NEVER):
    return publish_bundle(
        staging,
        output,
        backup_id=uuid4(),
        started_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
        window_seconds=600,
        context={"database": "fermplot_test_fs", "schema_revision": "x"},
        admitted={"projected_files": 1},
        storage_root=Path("/app/storage/uploads"),
        source_address="localhost:5532/fermplot_test_fs",
        exclusion_held=True,
        inventory=inventory,
        unavailable=[],
        checkpoint=checkpoint,
    )


def test_bundle_completes_atomically_after_every_directory_is_durable(tmp_path, monkeypatch):
    staging, inventory = _staged_bundle(tmp_path)
    output = tmp_path / "bundle"
    synced = []
    monkeypatch.setattr(service, "fsync_directory", lambda path: synced.append(Path(path)))

    manifest = _publish(staging, output, inventory)

    assert not staging.exists() and (output / "backup.json").is_file()
    tree = staging / "files" / ".scientific-inputs"
    nested = {staging / "files", tree, tree / "ws", tree / "ws" / "ab"}
    assert nested <= set(synced) and staging in synced
    assert synced[-1] == output.parent
    assert manifest["files"] == {
        "inventory": "files.jsonl",
        "inventory_sha256": inventory[0],
        "count": 1,
        "bytes": 3,
        "required_closure_complete": True,
        "unavailable_unpinned": [],
    }
    assert manifest["storage_root"] == "/app/storage/uploads"
    assert read_bundle_manifest(output)["bundle_digest"] == manifest["bundle_digest"]
    assert [item.key for item in iterate_inventory(output)] == [".scientific-inputs/ws/ab/chunk"]

    (output / "database.dump").write_bytes(b"PGDMP tampered")
    with pytest.raises(RetainedBackupError, match="database.dump differs"):
        read_bundle_manifest(output)


@pytest.mark.parametrize(
    "digest",
    [f"ghcr.io/sophieships/fermplot/backend@sha256:{'b' * 64}", None],
    ids=["registry-image", "local-build"],
)
def test_the_bundle_records_the_registry_digest_of_the_image_that_wrote_it(
    tmp_path, monkeypatch, digest
):
    if digest is None:
        monkeypatch.delenv("IMAGE_DIGEST", raising=False)
    else:
        monkeypatch.setenv("IMAGE_DIGEST", digest)
    staging, inventory = _staged_bundle(tmp_path)

    _publish(staging, tmp_path / "bundle", inventory)

    assert read_bundle_manifest(tmp_path / "bundle")["build"]["image_digest"] == digest


def test_no_completion_manifest_is_published_after_the_deadline(tmp_path):
    staging, inventory = _staged_bundle(tmp_path)

    with pytest.raises(RetainedBackupError, match="deadline"):
        _publish(staging, tmp_path / "bundle", inventory, checkpoint=_late)

    assert not (tmp_path / "bundle").exists()
    assert not (staging / "backup.json").exists()
    with pytest.raises(RetainedBackupError, match="no completed backup.json"):
        read_bundle_manifest(staging)
    assert os.path.isdir(staging)


def test_deadline_checkpoint_raises_the_named_code_only_after_expiry():
    deadline_checkpoint(FAR, RetainedBackupError, "retained_backup_deadline")()
    with pytest.raises(RetainedBackupError, match="retained_backup_deadline"):
        deadline_checkpoint(monotonic() - 1, RetainedBackupError, "retained_backup_deadline")()


@pytest.mark.parametrize(("exit_code", "stopped"), [(0, True), (1, False)])
def test_an_expired_client_reports_whether_docker_removed_its_container(
    tmp_path, monkeypatch, exit_code, stopped
):
    calls = tmp_path / "docker-calls"
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(f'#!/bin/sh\necho "$@" >> {calls}\nexit {exit_code}\n')
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{docker.parent}{os.pathsep}{os.environ['PATH']}")

    with pytest.raises(RetainedBackupError, match=f"stopped={stopped}$"):
        run_bounded(
            ["sleep", "30"],
            password="secret",
            deadline=monotonic() + 0.3,
            error=RetainedBackupError,
            container_name="fermplot-retained-dump-expired",
        )

    assert calls.read_text() == "rm -f fermplot-retained-dump-expired\n"
