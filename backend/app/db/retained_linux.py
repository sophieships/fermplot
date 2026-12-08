"""Launch retained operators in Linux while the host owns fixed PostgreSQL 16 clients."""

from __future__ import annotations

import argparse
import json
import os
import re
import select
import signal
import subprocess
import sys
from pathlib import Path
from time import monotonic
from types import FrameType
from typing import NoReturn
from uuid import uuid4

from sqlalchemy.engine import make_url

from app.db.client_dsn import OperatorDatabaseError, client_dbname
from app.db.retained_client import MAX_MESSAGE_BYTES, MAX_WINDOW_SECONDS, PREFIX
from app.db.test_database import apply_test_database_environment

ROOT = "/app/storage/uploads"
MOUNT = "/evidence"
MODULES = frozenset(
    {
        "app.db.retained_storage",
        "app.db.retained_backup",
        "app.db.retained_restore",
        "scripts.retained_restore_rehearsal",
    }
)


def translated_url(value: str, host: str) -> str:
    """Translate only the host, preserving the exact database, role, port and options."""
    original = make_url(value)
    if (
        not host
        or original.database in (None, "")
        or original.username in (None, "")
        or original.password is None
    ):
        raise ValueError("an explicit database, role, password and container host are required")
    translated = original.set(host=host)
    assert translated.set(host=original.host) == original
    return translated.render_as_string(hide_password=False)


def private_path(evidence: Path, key: str) -> Path:
    """Reject client paths outside the one invocation's private evidence directory."""
    candidate = Path(key)
    if (
        candidate.is_absolute()
        or not candidate.parts
        or any(p in {".", ".."} for p in candidate.parts)
    ):
        raise ValueError("invalid retained client evidence key")
    target = (evidence / candidate).resolve(strict=True)
    target.relative_to(evidence.resolve(strict=True))
    return target


def client_command(request: dict[str, str], *, evidence: Path, url: str) -> list[str]:
    """Build one of three fixed client commands; the coordinator cannot supply executable argv."""
    from app.services.retained_backup import DUMP_NAME, dump_command
    from app.services.retained_restore import list_command, restore_command

    if set(request) != {"id", "action", "directory", "snapshot"}:
        raise ValueError("invalid retained client request")
    if not all(isinstance(value, str) for value in request.values()):
        raise ValueError("invalid retained client field")
    directory = private_path(evidence, request["directory"])
    mount_directory = f"{MOUNT}/{directory.relative_to(evidence).as_posix()}"
    if request["action"] == "dump":
        if not re.fullmatch(r"[0-9A-F]+-[0-9A-F]+-[0-9]+", request["snapshot"]):
            raise ValueError("invalid PostgreSQL snapshot identity")
        return dump_command(
            make_url(url), snapshot=request["snapshot"], output=f"{mount_directory}/{DUMP_NAME}"
        )
    if request["snapshot"]:
        raise ValueError("restore requests cannot supply a snapshot")
    bundle_path = Path((directory / "bundle-key").read_text(encoding="utf-8"))
    bundle = private_path(evidence, bundle_path.relative_to(MOUNT).as_posix())
    dump_path = f"{MOUNT}/{bundle.relative_to(evidence).as_posix()}/{DUMP_NAME}"
    if request["action"] == "list":
        return list_command(dump_path)
    if request["action"] == "restore":
        private_path(evidence, f"{request['directory']}/restore.list")
        return restore_command(
            make_url(url), dump_path=dump_path, list_path=f"{mount_directory}/restore.list"
        )
    raise ValueError("unsupported retained client action")


def _wait(
    process: subprocess.Popen[bytes],
    *,
    deadline: float,
    coordinator: subprocess.Popen[bytes] | None = None,
) -> None:
    if monotonic() >= deadline:
        raise TimeoutError("Linux retained operator deadline expired")
    while process.poll() is None:
        if monotonic() >= deadline:
            raise TimeoutError("Linux retained operator deadline expired")
        if coordinator is not None and coordinator.poll() is not None:
            raise RuntimeError("Linux coordinator exited before its client completed")
        try:
            process.wait(timeout=min(0.2, max(0.001, deadline - monotonic())))
        except subprocess.TimeoutExpired:
            continue
    if process.returncode:
        raise RuntimeError(f"owned retained process exited with code {process.returncode}")


def _reap(process: subprocess.Popen[bytes] | None) -> None:
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def owned_container_present(name: str, owner: str) -> bool:
    """Confirm presence or absence through a responding daemon and an exact owner label."""
    result = subprocess.run(
        [
            "docker",
            "container",
            "ls",
            "--all",
            "--filter",
            f"name=^/{name}$",
            "--format",
            '{{.Names}} {{.Label "fermplot.retained.owner"}}',
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()
    if not result:
        return False
    if result != f"{name} {owner}":
        raise RuntimeError("container identity does not match this invocation's ownership")
    return True


def remove_owned_container(name: str, owner: str) -> None:
    """Remove only this invocation's container, then independently confirm its absence."""
    if not owned_container_present(name, owner):
        return
    subprocess.run(
        ["docker", "container", "rm", "--force", name],
        check=False,
        capture_output=True,
        timeout=30,
    )
    if owned_container_present(name, owner):
        raise RuntimeError("owned container remains present after removal")


def image_identity(reference: str) -> str:
    """Pin an already available image before the operator starts."""
    inspected = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", reference],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", inspected):
        raise ValueError("Docker did not return one exact image identity")
    return inspected


def registry_digest(reference: str) -> str | None:
    """The repo@sha256 reference Docker pulled the image by, or None when no one exists."""
    repo_digests = json.loads(
        subprocess.run(
            ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", reference],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout
    )
    digests = [
        digest
        for digest in repo_digests or []
        if re.fullmatch(r"[^\s@]+@sha256:[a-f0-9]{64}", digest)
    ]
    if reference in digests:
        return reference
    return digests[0] if len(digests) == 1 else None


def run_linux(
    *,
    module: str,
    arguments: list[str],
    environment: dict[str, str],
    evidence: Path,
    storage_volume: str | None,
    tmpfs: bool,
    app_image: str,
    pg_image: str,
    network: str,
    window_seconds: int,
    source_tree: Path | None = None,
) -> dict[str, object]:
    """Run one Linux coordinator and reap every client this invocation created.

    Only environment variable names enter Docker argv. Client stderr and coordinator output
    stay in the private evidence directory. A failed invocation keeps that evidence.
    """
    if module not in MODULES or (storage_volume is None) == (not tmpfs):
        raise ValueError("choose a fixed coordinator and exactly one volume or bounded tmpfs")
    if not 0 < window_seconds <= MAX_WINDOW_SECONDS:
        raise ValueError("invalid retained operator window")
    if not re.fullmatch(r"postgres:16(?:[.-][a-zA-Z0-9._-]+)?(?:@sha256:[a-f0-9]{64})?", pg_image):
        raise ValueError("the retained launcher requires an explicit PostgreSQL 16 image")
    evidence = evidence.resolve(strict=True)
    if evidence.stat().st_mode & 0o077:
        raise ValueError("evidence directory must be private (mode 0700)")
    app_identity, pg_identity = image_identity(app_image), image_identity(pg_image)
    app_digest = registry_digest(app_image)
    run_id = uuid4().hex
    name = f"fermplot-retained-{run_id}"
    command = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--name",
        name,
        "--network",
        network,
        "--add-host",
        "host.docker.internal:host-gateway",
        "--label",
        f"fermplot.retained.owner={run_id}",
        "--init",
        "--user",
        "0:0"
        if module == "scripts.retained_restore_rehearsal" and arguments[:1] == ["initialize"]
        else f"{os.getuid()}:{os.getgid()}",
        "--mount",
        f"type=bind,src={evidence},dst={MOUNT}",
    ]
    if tmpfs:
        command += ["--tmpfs", "/app/storage:rw,size=128m,mode=0777"]
    else:
        command += ["--mount", f"type=volume,src={storage_volume},dst=/app/storage,volume-nocopy"]
    if source_tree is not None:
        for directory in ("tests", "scripts"):
            command += [
                "--mount",
                f"type=bind,src={source_tree.resolve() / directory},dst=/app/{directory},readonly",
            ]
    child_environment = {
        **environment,
        "UPLOAD_STORAGE_DIR": ROOT,
        "PYTHONUNBUFFERED": "1",
        "FEATURE_RESPONSES_ENABLED": "false",
    }
    if app_digest is not None:
        child_environment["IMAGE_DIGEST"] = app_digest
    for key in sorted(child_environment):
        command += ["-e", key]
    command += [app_identity, "python", "-m", module, *arguments]
    deadline = monotonic() + window_seconds
    process = client = None
    client_name = None
    client_records = []
    owned_names = [name]
    owned_processes = {}
    old_handler = signal.getsignal(signal.SIGTERM)

    def terminate(_signum: int, _frame: FrameType | None) -> NoReturn:
        raise InterruptedError("retained launcher interrupted")

    signal.signal(signal.SIGTERM, terminate)
    try:
        with (evidence / f"{name}.stderr").open("xb") as stderr:
            process = subprocess.Popen(
                command,
                env={**os.environ, **child_environment},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr,
                bufsize=0,
            )
            owned_processes[name] = process
            assert process.stdin is not None and process.stdout is not None
            buffer = b""
            with (evidence / f"{name}.stdout").open("xb") as output:
                while True:
                    if monotonic() >= deadline:
                        raise TimeoutError("Linux retained operator deadline expired")
                    if not select.select(
                        [process.stdout], [], [], min(0.2, deadline - monotonic())
                    )[0]:
                        continue
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    output.write(chunk)
                    output.flush()
                    buffer += chunk
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        if not line.startswith(PREFIX.encode()):
                            continue
                        if len(line) > MAX_MESSAGE_BYTES:
                            raise ValueError("oversized retained client request")
                        request = json.loads(line[len(PREFIX) :])
                        client_args = client_command(
                            request,
                            evidence=evidence,
                            url=child_environment["MIGRATION_DATABASE_URL"],
                        )
                        password = make_url(child_environment["MIGRATION_DATABASE_URL"]).password
                        if password is None:
                            raise ValueError("MIGRATION_DATABASE_URL must include a password")
                        client_name = f"{name}-client-{len(client_records)}"
                        owned_names.append(client_name)
                        client_run = [
                            "docker",
                            "run",
                            "--rm",
                            "--name",
                            client_name,
                            "--user",
                            f"{os.getuid()}:{os.getgid()}",
                            "--network",
                            network,
                            "--add-host",
                            "host.docker.internal:host-gateway",
                            "--label",
                            f"fermplot.retained.owner={run_id}",
                            "-e",
                            "PGPASSWORD",
                            "--mount",
                            f"type=bind,src={evidence},dst={MOUNT}",
                            pg_identity,
                            *client_args,
                        ]
                        directory = private_path(evidence, request["directory"])
                        result_path = (
                            directory / "archive.list"
                            if request["action"] == "list"
                            else (evidence / f"{client_name}.stdout")
                        )
                        with result_path.open("xb") as result:
                            client = subprocess.Popen(
                                client_run,
                                env={**os.environ, "PGPASSWORD": password},
                                stdout=result,
                                stderr=stderr,
                            )
                            owned_processes[client_name] = client
                            _wait(client, deadline=deadline, coordinator=process)
                        remove_owned_container(client_name, run_id)
                        client_records.append({"action": request["action"], "exit_code": 0})
                        client = None
                        client_name = None
                        process.stdin.write(
                            json.dumps({"id": request["id"], "ok": True}).encode() + b"\n"
                        )
                        process.stdin.flush()
                    if len(buffer) > 1024 * 1024:
                        raise ValueError("unterminated retained coordinator output")
            _wait(process, deadline=deadline)
        return {
            "run_id": run_id,
            "app_image": app_image,
            "pg_image": pg_image,
            "app_image_id": app_identity,
            "app_image_digest": app_digest,
            "pg_image_id": pg_identity,
            "filesystem": "tmpfs (nondurable fixture)" if tmpfs else "Docker named volume",
            "clients": client_records,
        }
    finally:
        cleanup = []
        cleanup_errors = []
        if process is not None and process.stdin is not None:
            try:
                process.stdin.close()
            except OSError as error:
                cleanup_errors.append(error)
        for owned_name in reversed(owned_names):
            try:
                remove_owned_container(owned_name, run_id)
                cleanup.append({"container": owned_name, "absence_confirmed": True})
            except (OSError, subprocess.SubprocessError, RuntimeError) as error:
                cleanup_errors.append(error)
                cleanup.append(
                    {
                        "container": owned_name,
                        "absence_confirmed": False,
                        "error_type": type(error).__name__,
                    }
                )
            finally:
                try:
                    _reap(owned_processes.get(owned_name))
                except (OSError, subprocess.SubprocessError) as error:
                    cleanup_errors.append(error)
        signal.signal(signal.SIGTERM, old_handler)
        with (evidence / f"{name}.cleanup.json").open("x") as record:
            json.dump(cleanup, record, sort_keys=True)
        if cleanup_errors:
            raise ExceptionGroup("owned retained process cleanup failed", cleanup_errors)
        if monotonic() >= deadline:
            raise TimeoutError("Linux retained operator deadline expired during cleanup")


def main() -> int:
    """Launch a backup or reviewed fresh-target restore without Docker inside the app image."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["storage", "backup", "restore"])
    parser.add_argument("--app-image", required=True)
    parser.add_argument("--pg-image", default="postgres:16-alpine")
    parser.add_argument("--network", default="bridge")
    parser.add_argument("--database-host", default="host.docker.internal")
    parser.add_argument("--storage-volume", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--window-seconds", type=int, required=True)
    raw_arguments = sys.argv[1:]
    separator = raw_arguments.index("--") if "--" in raw_arguments else len(raw_arguments)
    args = parser.parse_args(raw_arguments[:separator])
    arguments = raw_arguments[separator + 1 :]
    if not arguments:
        parser.error("operator arguments must follow --")
    if args.operation == "restore":
        config = apply_test_database_environment()
        values = config.child_environment({})
    else:
        values = {key: os.environ[key] for key in ("DATABASE_URL", "MIGRATION_DATABASE_URL")}
    values = {key: translated_url(value, args.database_host) for key, value in values.items()}
    if args.operation == "backup" or (
        args.operation == "restore" and "--measure-destination" not in arguments
    ):
        try:
            client_dbname(make_url(values["MIGRATION_DATABASE_URL"]))
        except OperatorDatabaseError as error:
            parser.error(str(error))
        arguments += ["--external-client", "--window-seconds", str(args.window_seconds)]
    if args.operation == "restore" and "--measure-destination" not in arguments:
        arguments += ["--client-directory", f"{MOUNT}/client-{uuid4().hex}"]
    report = run_linux(
        module=f"app.db.retained_{args.operation}",
        arguments=arguments,
        environment=values,
        evidence=args.evidence,
        storage_volume=args.storage_volume,
        tmpfs=False,
        app_image=args.app_image,
        pg_image=args.pg_image,
        network=args.network,
        window_seconds=args.window_seconds,
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
