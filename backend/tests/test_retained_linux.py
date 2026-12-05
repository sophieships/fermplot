"""Fixed Linux client protocol, confined mounts and owned process failure handling."""

import json
from time import monotonic
from unittest.mock import Mock

import pytest
from sqlalchemy.engine import make_url

from app.db import retained_client, retained_linux
from app.db.retained_client import RetainedClientError
from app.db.retained_linux import client_command, private_path, translated_url

URL = "postgresql+psycopg://owner:secret@localhost:5532/fermplot_test_fs?sslmode=prefer&application_name=restore"


def test_container_translation_preserves_exact_target_options_and_role():
    original = make_url(URL)
    translated = make_url(translated_url(URL, "host.docker.internal"))
    assert translated.host == "host.docker.internal"
    assert translated.set(host=original.host) == original


def test_client_actions_are_fixed_and_confined(tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    command = client_command(
        {
            "id": "request",
            "action": "dump",
            "directory": "staging",
            "snapshot": "00000003-0000001B-1",
        },
        evidence=tmp_path,
        url=URL,
    )
    assert command[0] == "pg_dump" and "secret" not in " ".join(command)
    assert "--file=/evidence/staging/database.dump" in command
    with pytest.raises(ValueError, match="invalid retained client request"):
        client_command({"action": "exec", "command": "sh"}, evidence=tmp_path, url=URL)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "database.dump").touch()
    (staging / "bundle-key").write_text("/evidence/bundle", encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported retained client action"):
        client_command(
            {"id": "request", "action": "exec", "directory": "staging", "snapshot": ""},
            evidence=tmp_path,
            url=URL,
        )
    with pytest.raises(ValueError, match="evidence key"):
        private_path(tmp_path, "../escape")
    outside = tmp_path.parent / f"outside-{tmp_path.name}"
    outside.mkdir()
    (tmp_path / "outside").symlink_to(outside)
    with pytest.raises(ValueError, match="outside.*subpath"):
        private_path(tmp_path, "outside")


@pytest.mark.parametrize(
    "reply", [b"", b'{"id":"wrong","ok":true}\n', b'{"id":"request","ok":false}\n']
)
def test_client_eof_or_failure_never_acknowledges_backup(tmp_path, monkeypatch, reply):
    monkeypatch.setattr(retained_client, "evidence_key", lambda _: "staging")
    monkeypatch.setattr(retained_client, "uuid4", lambda: "request")
    monkeypatch.setattr(retained_client.sys, "stdin", Mock())
    monkeypatch.setattr(retained_client.os, "read", lambda *_: reply)
    monkeypatch.setattr(retained_client.select, "select", lambda *_: ([1], [], []))
    with pytest.raises(RetainedClientError):
        retained_client.request_client(
            "dump", directory=tmp_path, deadline=monotonic() + 1, snapshot="1-1-1"
        )


def test_client_only_accepts_its_success_acknowledgement(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(retained_client, "evidence_key", lambda _: "staging")
    monkeypatch.setattr(retained_client, "uuid4", lambda: "request")
    monkeypatch.setattr(retained_client.sys, "stdin", Mock())
    monkeypatch.setattr(retained_client.os, "read", lambda *_: b'{"id":"request","ok":true}\n')
    monkeypatch.setattr(retained_client.select, "select", lambda *_: ([1], [], []))
    retained_client.request_client(
        "dump", directory=tmp_path, deadline=monotonic() + 1, snapshot="1-1-1"
    )
    request = json.loads(capsys.readouterr().out.removeprefix(retained_client.PREFIX))
    assert request["action"] == "dump" and request["snapshot"] == "1-1-1"


def test_client_deadline_does_not_wait_for_a_late_acknowledgement(tmp_path, monkeypatch):
    monkeypatch.setattr(retained_client, "evidence_key", lambda _: "staging")
    with pytest.raises(RetainedClientError, match="deadline"):
        retained_client.request_client("dump", directory=tmp_path, deadline=monotonic() - 1)


def test_coordinator_death_aborts_its_running_client():
    client = Mock()
    client.poll.return_value = None
    coordinator = Mock()
    coordinator.poll.return_value = 1
    with pytest.raises(RuntimeError, match="coordinator exited"):
        retained_linux._wait(client, deadline=monotonic() + 10, coordinator=coordinator)
    client.wait.assert_not_called()


def test_launcher_does_not_accept_non_pg16_images(tmp_path):
    with pytest.raises(ValueError, match="PostgreSQL 16"):
        retained_linux.run_linux(
            module="app.db.retained_backup",
            arguments=[],
            environment={},
            evidence=tmp_path,
            storage_volume="owned",
            tmpfs=False,
            app_image="owned-backend",
            pg_image="postgres:17",
            network="bridge",
            window_seconds=10,
        )


DIGEST = f"ghcr.io/sophieships/fermplot/backend@sha256:{'b' * 64}"


@pytest.mark.parametrize("digest", [DIGEST, None], ids=["registry-image", "local-build"])
def test_linux_operator_mounts_shared_lock_parent_and_host_private_evidence(
    tmp_path, monkeypatch, digest
):
    import io
    import os

    tmp_path.chmod(0o700)
    reader, writer = os.pipe()
    os.close(writer)
    process = Mock(stdin=io.BytesIO(), stdout=os.fdopen(reader, "rb"), returncode=0)
    process.poll.return_value = 0
    popen = Mock(return_value=process)
    monkeypatch.setattr(retained_linux.subprocess, "Popen", popen)
    monkeypatch.setattr(retained_linux, "image_identity", lambda _: "sha256:" + "a" * 64)
    monkeypatch.setattr(retained_linux, "registry_digest", lambda _: digest)
    cleanup = Mock()
    monkeypatch.setattr(retained_linux, "remove_owned_container", cleanup)
    try:
        report = retained_linux.run_linux(
            module="app.db.retained_backup",
            arguments=[],
            environment={"MIGRATION_DATABASE_URL": URL},
            evidence=tmp_path,
            storage_volume="owned",
            tmpfs=False,
            app_image="owned-backend",
            pg_image="postgres:16-alpine",
            network="bridge",
            window_seconds=10,
        )
    finally:
        process.stdout.close()
    command = popen.call_args.args[0]
    assert "type=volume,src=owned,dst=/app/storage,volume-nocopy" in command
    assert f"type=bind,src={tmp_path},dst=/evidence" in command
    assert f"{os.getuid()}:{os.getgid()}" in command
    assert URL not in command and "secret" not in " ".join(command)
    assert report["clients"] == []
    cleanup.assert_called_once()
    assert report["app_image_id"] == "sha256:" + "a" * 64
    assert report["app_image_digest"] == digest
    assert ("IMAGE_DIGEST" in command) == (digest is not None)
    assert popen.call_args.kwargs["env"].get("IMAGE_DIGEST") == digest


@pytest.mark.parametrize(
    ("request_fields", "url", "message"),
    [
        ({"id": "x"}, URL, "invalid retained client request"),
        (
            {"id": "x", "action": "restore", "directory": "staging", "snapshot": ""},
            "postgresql+psycopg://owner@localhost:5532/fermplot_test_fs",
            "MIGRATION_DATABASE_URL must include a password",
        ),
    ],
    ids=["invalid-request", "missing-password"],
)
def test_a_failed_invocation_terminates_the_coordinator_it_started(
    tmp_path, monkeypatch, request_fields, url, message
):
    import io
    import os

    tmp_path.chmod(0o700)
    staging = tmp_path / "staging"
    staging.mkdir()
    (tmp_path / "bundle").mkdir()
    (staging / "bundle-key").write_text("/evidence/bundle")
    (staging / "restore.list").touch()
    reader, writer = os.pipe()
    os.write(writer, f"{retained_client.PREFIX}{json.dumps(request_fields)}\n".encode())
    os.close(writer)
    process = Mock(stdin=io.BytesIO(), stdout=os.fdopen(reader, "rb"), returncode=None)
    process.poll.return_value = None
    popen = Mock(
        side_effect=[process, pytest.fail.Exception("unexpected client launch", pytrace=False)]
    )
    monkeypatch.setattr(retained_linux.subprocess, "Popen", popen)
    monkeypatch.setattr(retained_linux, "image_identity", lambda _: "sha256:" + "a" * 64)
    monkeypatch.setattr(retained_linux, "registry_digest", lambda _: None)
    monkeypatch.setattr(retained_linux, "remove_owned_container", Mock())
    try:
        with pytest.raises(ValueError, match=message):
            retained_linux.run_linux(
                module="app.db.retained_restore",
                arguments=[],
                environment={"MIGRATION_DATABASE_URL": url},
                evidence=tmp_path,
                storage_volume="owned",
                tmpfs=False,
                app_image="owned-backend",
                pg_image="postgres:16-alpine",
                network="bridge",
                window_seconds=10,
            )
    finally:
        process.stdout.close()
    popen.assert_called_once()
    process.terminate.assert_called_once_with()
    process.wait.assert_called_once_with(timeout=5)


@pytest.mark.parametrize(
    ("reference", "repo_digests", "expected"),
    [
        ("owned-backend:sha-1", [DIGEST], DIGEST),
        (DIGEST, [f"mirror.example/fermplot/backend@sha256:{'c' * 64}", DIGEST], DIGEST),
        (
            "owned-backend:sha-1",
            [DIGEST, f"mirror.example/fermplot/backend@sha256:{'c' * 64}"],
            None,
        ),
        ("fermplot-retained-rehearsal:abc", [], None),
    ],
    ids=["pulled", "named-by-digest", "two-registries", "local-build"],
)
def test_the_registry_digest_is_the_one_docker_pulled_the_image_by(
    monkeypatch, reference, repo_digests, expected
):
    monkeypatch.setattr(
        retained_linux.subprocess,
        "run",
        Mock(return_value=Mock(stdout=json.dumps(repo_digests) + "\n")),
    )

    assert retained_linux.registry_digest(reference) == expected


@pytest.mark.parametrize("present", [False, True])
def test_cleanup_confirms_absence_even_when_docker_cli_already_exited(monkeypatch, present):
    presence = Mock(side_effect=[True, False] if present else [False])
    removed = Mock(return_value=Mock(returncode=1))
    monkeypatch.setattr(retained_linux, "owned_container_present", presence)
    monkeypatch.setattr(retained_linux.subprocess, "run", removed)
    retained_linux.remove_owned_container("owned-client", "owner-token")
    assert removed.call_count == int(present)
    assert presence.call_count == 1 + int(present)


def test_daemon_failure_is_not_container_absence(monkeypatch):
    import subprocess

    monkeypatch.setattr(
        retained_linux.subprocess,
        "run",
        Mock(side_effect=subprocess.CalledProcessError(1, "docker")),
    )
    with pytest.raises(subprocess.CalledProcessError):
        retained_linux.owned_container_present("owned-client", "owner-token")


def test_cleanup_refuses_a_container_with_another_owner(monkeypatch):
    monkeypatch.setattr(
        retained_linux.subprocess,
        "run",
        Mock(return_value=Mock(stdout="owned-client someone-else")),
    )
    with pytest.raises(RuntimeError, match="ownership"):
        retained_linux.remove_owned_container("owned-client", "owner-token")
