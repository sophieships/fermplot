"""Retained backup bundles: snapshot file closure, verified copies and completion."""

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url

from app.db.retained_backup import docker_dump_client
from app.services.retained_backup import (
    CopiedFile,
    RequiredFile,
    RetainedBackupError,
    _claim,
    copy_required_files,
    copy_verified,
    dump_command,
    iterate_inventory,
    publish_bundle,
    read_bundle_manifest,
    write_file_inventory,
)

DATABASE_URL = make_url("postgresql+psycopg://fermplot:secret@localhost:5532/fermplot_test_fs")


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
        root / "s" / "run.csv", staging / "files" / "s" / "run.csv", _required("s/run.csv", payload)
    )

    assert (copied.sha256, copied.bytes) == (_sha(payload), len(payload))
    assert (staging / "files" / "s" / "run.csv").read_bytes() == payload
    assert not list((staging / "files" / "s").glob(".copying-*"))
    with pytest.raises(RetainedBackupError, match="digest differs"):
        copy_verified(root / "s" / "run.csv", staging / "other.csv", _required("s/run.csv", b"x"))
    (root / "link.csv").symlink_to(root / "s" / "run.csv")
    with pytest.raises(OSError):
        copy_verified(root / "link.csv", staging / "link.csv", _required("link.csv"))


def test_missing_required_file_fails_while_missing_unpinned_is_listed(tmp_path):
    root = tmp_path / "root"
    (root / "u").mkdir(parents=True)
    (root / "u" / "orig.csv").write_bytes(b"orig")
    files = [
        _required("u/orig.csv", b"orig", role="original_upload", required=False),
        _required("u/truth.json", role="synthetic_truth", required=False, digest=False),
    ]

    copied, unavailable = copy_required_files(files, storage_root=root, staging=tmp_path / "s")

    assert [item.key for item in copied] == ["u/orig.csv"]
    assert unavailable == ["u/truth.json"]
    with pytest.raises(RetainedBackupError, match="required retained file .* is missing"):
        copy_required_files(
            [_required(".scientific-inputs/w/ab/abc", b"chunk")],
            storage_root=root,
            staging=tmp_path / "s2",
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


def test_docker_client_reaches_the_same_database_through_an_explicit_translation(tmp_path):
    client, url, output = docker_dump_client(
        image="postgres:16-alpine",
        network="fermplot_network",
        staging=tmp_path,
        database_url=DATABASE_URL,
        container_url=make_url("postgresql://fermplot@db:5432/fermplot_test_fs"),
    )

    assert client[:2] == ("docker", "run") and client[-1] == "pg_dump"
    assert "PGPASSWORD" in client and "secret" not in " ".join(client)
    assert (url.host, url.password) == ("db", "secret")
    assert output == "/bundle/database.dump"
    with pytest.raises(ValueError, match="same database and role"):
        docker_dump_client(
            image="postgres:16-alpine",
            network="fermplot_network",
            staging=tmp_path,
            database_url=DATABASE_URL,
            container_url=make_url("postgresql://fermplot@db:5432/fermplot"),
        )


def _staged_bundle(tmp_path):
    staging = tmp_path / ".bundle.staging"
    staging.mkdir()
    (staging / "database.dump").write_bytes(b"PGDMP synthetic dump bytes")
    copied = [CopiedFile("a/x.csv", "original_upload", "a" * 64, 3, "a" * 64)]
    digest, lines = write_file_inventory(copied, staging / "files.jsonl")
    return staging, copied, digest, lines


def test_bundle_completes_atomically_and_reverifies_its_own_digests(tmp_path):
    staging, copied, digest, lines = _staged_bundle(tmp_path)
    output = tmp_path / "bundle"

    manifest = publish_bundle(
        staging,
        output,
        backup_id=uuid4(),
        started_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
        context={"database": "fermplot_test_fs", "schema_revision": "x"},
        storage_root=tmp_path / "source-root",
        source_address="localhost:5532/fermplot_test_fs",
        exclusion_held=True,
        copied=copied,
        unavailable=[],
        inventory_digest=digest,
        inventory_lines=lines,
    )

    assert not staging.exists() and (output / "backup.json").is_file()
    assert manifest["storage_root"] == str(tmp_path / "source-root")
    assert manifest["files"] == {
        "inventory": "files.jsonl",
        "inventory_sha256": digest,
        "count": 1,
        "bytes": 3,
        "required_closure_complete": True,
        "unavailable_unpinned": [],
    }
    assert read_bundle_manifest(output)["bundle_digest"] == manifest["bundle_digest"]
    assert [item.key for item in iterate_inventory(output)] == ["a/x.csv"]

    (output / "database.dump").write_bytes(b"PGDMP tampered")
    with pytest.raises(RetainedBackupError, match="database.dump differs"):
        read_bundle_manifest(output)


def test_incomplete_staging_has_no_manifest_and_is_refused(tmp_path):
    staging, *_ = _staged_bundle(tmp_path)

    with pytest.raises(RetainedBackupError, match="no completed backup.json"):
        read_bundle_manifest(staging)
    assert not (staging / "backup.json").exists()
    assert os.path.isdir(staging)
    assert Path(staging / "files.jsonl").read_text().count("\n") == 1
