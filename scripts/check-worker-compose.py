#!/usr/bin/env python3
"""Validate API and worker deployments across environments."""

from __future__ import annotations

import json
import os
import subprocess
from ipaddress import ip_address
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_CONNECTIONS = 100
RESERVED_CONNECTIONS = 20
# Unpooled, on top of the worker's pool: each of the four job threads holds its loop, its
# heartbeat and its body's control and science connections at once, plus the reaper's one
# and the wake listener's one.
WORKER_JOB_CONNECTIONS = 18
# The parent, not `uploads`: the retained-file exclusion locks are created beside
# `uploads`, so a service mounting only `uploads` holds locks nothing else can see.
STORAGE_PARENT = "/app/storage"
DROP_OWNER_CREDENTIALS = "/app/drop-owner-credentials.sh"


def _render_compose(
    overlays: tuple[str, ...],
    env_file: str | None = None,
    compose_command: tuple[str, ...] = ("docker", "compose"),
    *,
    environment: dict[str, str] | None = None,
) -> dict[str, object]:
    command = [*compose_command]
    env = os.environ | (environment or {}) | {"COMPOSE_PROFILES": ""}
    if env_file is not None:
        command += ["--env-file", env_file]
        env["FERMPLOT_ENV_FILE"] = env_file
    command += ["-f", "docker-compose.base.yml"]
    for overlay in overlays:
        command += ["-f", overlay]
    completed = subprocess.run(
        [*command, "config", "--format", "json"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def _environment(service: dict[str, object]) -> dict[str, str]:
    environment = service.get("environment")
    if not isinstance(environment, dict):
        raise AssertionError("service environment must render as an object")
    return {str(key): str(value) for key, value in environment.items()}


def _mount_source(service: dict[str, object], target: str) -> str:
    volumes = service.get("volumes")
    if not isinstance(volumes, list):
        raise AssertionError(f"service has no volumes for {target}")
    for volume in volumes:
        if isinstance(volume, dict) and volume.get("target") == target:
            return str(volume.get("source"))
    raise AssertionError(f"service does not mount {target}")


def _object(value: object, name: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise AssertionError(f"{name} must be an object")
    return value


def _services(config: dict[str, object]) -> dict[str, dict[str, object]]:
    services = config.get("services")
    if not isinstance(services, dict):
        raise AssertionError("rendered compose has no services")
    return {name: _object(service, f"{name} service") for name, service in services.items()}


def verify_shared_storage(config: dict[str, object]) -> str:
    """Check that every backend service shares one storage parent and return its source.

    Raises:
        AssertionError: A service mounts a different parent or stores uploads outside it.
    """
    return _shared_storage(_services(config))


def _shared_storage(services: dict[str, dict[str, object]]) -> str:
    selected = {name: services[name] for name in ("backend", "worker")}
    shared = _mount_source(selected["backend"], STORAGE_PARENT)
    for name, service in selected.items():
        source = _mount_source(service, STORAGE_PARENT)
        assert source == shared, (
            f"{name} mounts {source} at {STORAGE_PARENT} but the API mounts {shared}; "
            "the retained-file exclusion locks are siblings of uploads, so services "
            "on different parents cannot exclude each other"
        )
        upload_directory = _environment(service)["UPLOAD_STORAGE_DIR"]
        assert upload_directory.startswith(f"{STORAGE_PARENT}/"), (
            f"{name} stores uploads at {upload_directory}, outside the shared "
            f"{STORAGE_PARENT} mount"
        )
    return shared


def verify(config: dict[str, object], *, production: bool = True) -> str:
    """Check worker configuration and storage, including production connection budgets.

    Raises:
        AssertionError: A service, its shared storage mount or the budget has drifted.
    """
    services = _services(config)
    backend = services["backend"]
    worker = services["worker"]

    assert worker.get("image") == backend.get("image")
    assert worker.get("command") == [DROP_OWNER_CREDENTIALS, "python", "-m", "app.workers"], (
        f"the worker must start through {DROP_OWNER_CREDENTIALS} or it keeps the owner's "
        "database credentials"
    )
    assert backend.get("entrypoint") == ["/app/docker-entrypoint.sh"], (
        "the backend must start through docker-entrypoint.sh or it keeps the owner's "
        "database credentials"
    )
    assert worker.get("restart") == "unless-stopped"
    dependencies = _object(worker.get("depends_on", {}), "worker depends_on")
    backend_dependency = _object(dependencies.get("backend", {}), "worker backend dependency")
    assert backend_dependency.get("condition") == "service_healthy"
    assert worker.get("stop_grace_period"), (
        "without a grace period a stop kills a running job before it can requeue"
    )

    shared = _shared_storage(services)
    if not production:
        for name, service in services.items():
            ports = service.get("ports", [])
            if not isinstance(ports, list):
                raise AssertionError(f"{name} ports must be a list")
            for binding in ports:
                port = _object(binding, f"{name} port")
                host_ip = port.get("host_ip", "0.0.0.0")
                if not isinstance(host_ip, (str, bytes, int)):
                    raise AssertionError(f"{name} port has an invalid host_ip")
                assert ip_address(host_ip).is_loopback, (
                    f"{name} publishes port {port.get('published') or port.get('target')} "
                    "outside loopback"
                )
        return f"Development compose workers verified: storage parent={shared}."
    unrestarted = sorted(
        name
        for name, service in services.items()
        if service.get("restart") != "unless-stopped"
    )
    assert not unrestarted, f"{', '.join(unrestarted)} would stay down after a host reboot"
    unbounded = []
    for name, service in services.items():
        logging = _object(service.get("logging") or {}, f"{name} logging")
        options = _object(logging.get("options") or {}, f"{name} logging options")
        if logging.get("driver") not in ("json-file", "local") or not {"max-size", "max-file"} <= options.keys():
            unbounded.append(name)
    assert not unbounded, f"{', '.join(sorted(unbounded))} would log to the root volume without bound"
    networks = _object(config["networks"], "compose networks")
    frontend_networks = _object(services["frontend"]["networks"], "frontend networks")
    routed = sorted(
        name
        for name in frontend_networks
        if not _object(networks[name], f"{name} network").get("internal")
    )
    assert not routed, f"the frontend reaches the internet and instance metadata via {routed}"
    worker_networks = _object(worker["networks"], "worker networks")
    backend_networks = _object(backend["networks"], "backend networks")
    database_networks = _object(services["db"]["networks"], "database networks")
    with_backend = sorted(worker_networks.keys() & backend_networks.keys())
    assert not with_backend, f"the worker shares {with_backend} with the backend"
    assert worker_networks.keys() & database_networks.keys(), (
        "the worker has no network in common with Postgres"
    )
    routed = sorted(
        name for name in worker_networks if not _object(networks[name], f"{name} network").get("internal")
    )
    assert not routed, f"the worker reaches the internet and instance metadata via {routed}"
    assert worker.get("mem_limit") and worker.get("memswap_limit") == worker.get("mem_limit"), (
        "an unbounded worker lets one scientific job take the host's memory"
    )
    api_env = _environment(backend)
    worker_env = _environment(worker)
    database = services["db"]
    db_env = _environment(database)
    assert "JWT_SECRET" in api_env, "the API needs the production session signing key"
    worker_credentials = {"JWT_SECRET", "MIGRATION_DATABASE_URL", "POSTGRES_PASSWORD"}
    assert worker_credentials.isdisjoint(worker_env), (
        "the worker received API or database owner credentials"
    )
    assert "IMAGE_TAG" in worker_env, "the worker records IMAGE_TAG as job provenance"
    db_credentials = {"JWT_SECRET", "DATABASE_URL", "MIGRATION_DATABASE_URL"}
    assert db_credentials.isdisjoint(db_env), (
        "the database received API or application connection credentials"
    )
    assert _object(database["environment"], "db environment").get("PGDATA", "") is not None, (
        "an unset bare PGDATA removes the postgres image's data directory"
    )
    api_ceiling = int(api_env["POOL_SIZE"]) + int(api_env["POOL_MAX_OVERFLOW"])
    worker_ceiling = int(worker_env["POOL_SIZE"]) + int(
        worker_env["POOL_MAX_OVERFLOW"]
    )
    projected = api_ceiling + worker_ceiling + WORKER_JOB_CONNECTIONS
    available = SERVER_CONNECTIONS - RESERVED_CONNECTIONS
    assert projected <= available, (
        f"API + worker project {projected} connections but only {available} are "
        "available after the operator reserve"
    )
    return (
        "Production compose worker verified: "
        f"storage parent={shared}, API={api_ceiling}, worker={worker_ceiling}, "
        f"worker jobs={WORKER_JOB_CONNECTIONS}, "
        f"projected={projected}, "
        f"server headroom={SERVER_CONNECTIONS - projected}."
    )


def main() -> int:
    """Render compose and fail when the worker, storage or connection budget drifts."""
    environments = {
        "development": (("docker-compose.dev.yml",), None, {}),
        "production": (("docker-compose.prod.yml",), ".env.prod.example", {}),
        "prototype": (
            ("docker-compose.prod.yml", "docker-compose.proto.yml"),
            ".env.prod.example",
            {
                "IMAGE_TAG": "compose-check",
                "FERMPLOT_DATA_ROOT": "/srv/fermplot-proto",
                "FERMPLOT_CORPUS_ROOT": "/srv/fermplot-proto/corpus",
            },
        ),
    }
    for name, (overlays, env_file, environment) in environments.items():
        config = _render_compose(overlays, env_file, environment=environment)
        if name == "prototype":
            services = _services(config)
            for service in ("backend", "worker", "frontend"):
                rendered = services[service]
                image = "frontend" if service == "frontend" else "backend"
                assert rendered["image"] == f"fermplot-{image}:compose-check"
                assert rendered["pull_policy"] == "never"
        print(f"{name}: {verify(config, production=name != 'development')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
