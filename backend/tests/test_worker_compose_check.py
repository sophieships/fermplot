"""Contract tests for the deployment check (scripts/check-worker-compose.py)."""

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check-worker-compose.py"
SPEC = importlib.util.spec_from_file_location("check_worker_compose", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
check_worker_compose = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = check_worker_compose
SPEC.loader.exec_module(check_worker_compose)

STORAGE_PARENT = check_worker_compose.STORAGE_PARENT
UPLOADS = f"{STORAGE_PARENT}/uploads"
SHARED_SOURCE = "/srv/fermplot/storage"
BACKEND_SERVICES = ("backend", "worker")
WORKER_COMMAND = ["/app/drop-owner-credentials.sh", "python", "-m", "app.workers"]


def _service(command: list[str]) -> dict[str, Any]:
    return {
        "image": "ghcr.io/example/fermplot/backend:pinned",
        "command": command,
        "restart": "unless-stopped",
        "depends_on": {"backend": {"condition": "service_healthy"}},
        "environment": {
            "UPLOAD_STORAGE_DIR": UPLOADS,
            "POOL_SIZE": "5",
            "POOL_MAX_OVERFLOW": "5",
        },
        "volumes": [{"source": SHARED_SOURCE, "target": STORAGE_PARENT}],
    }


@pytest.fixture
def rendered() -> dict[str, Any]:
    worker = _service(WORKER_COMMAND)
    worker["environment"] |= {"POOL_SIZE": "2", "POOL_MAX_OVERFLOW": "1", "IMAGE_TAG": "pinned"}
    worker |= {
        "stop_grace_period": "1m15s",
        "mem_limit": "2147483648",
        "memswap_limit": "2147483648",
    }
    backend = _service(["python", "-m", "uvicorn", "app.main:app"])
    backend["entrypoint"] = ["/app/docker-entrypoint.sh"]
    backend["environment"]["JWT_SECRET"] = "fixture-session-key"
    backend["networks"] = {"fermplot_network": None}
    worker["networks"] = {"worker_network": None}
    services: dict[str, dict[str, Any]] = {
        "backend": backend,
        "worker": worker,
        "db": {
            "environment": {"POSTGRES_PASSWORD": "fixture-owner-password"},
            "networks": {"fermplot_network": None, "worker_network": None},
            "restart": "unless-stopped",
        },
        "frontend": {
            "image": "ghcr.io/example/fermplot/frontend:pinned",
            "restart": "unless-stopped",
            "networks": {"frontend_network": None},
        },
    }
    for service in services.values():
        service["logging"] = {
            "driver": "json-file",
            "options": {"max-size": "10m", "max-file": "3"},
        }
    return {
        "services": services,
        "networks": {
            "fermplot_network": {"name": "fermplot_fermplot_network"},
            "frontend_network": {"name": "fermplot_frontend_network", "internal": True},
            "worker_network": {"name": "fermplot_worker_network", "internal": True},
        },
    }


def test_a_shared_storage_parent_passes_and_is_reported(rendered: dict[str, Any]):
    assert check_worker_compose.verify_shared_storage(rendered) == SHARED_SOURCE
    summary = check_worker_compose.verify(rendered)
    assert f"storage parent={SHARED_SOURCE}" in summary
    assert "API=10, worker=3, worker jobs=18, projected=31" in summary
    assert "server headroom=69" in summary


def test_a_worker_on_another_storage_parent_is_refused(rendered: dict[str, Any]):
    rendered["services"]["worker"]["volumes"] = [
        {"source": "/srv/fermplot/other", "target": STORAGE_PARENT}
    ]
    with pytest.raises(AssertionError, match="cannot exclude each other"):
        check_worker_compose.verify_shared_storage(rendered)


@pytest.mark.parametrize("service", BACKEND_SERVICES)
def test_mounting_only_uploads_is_refused(rendered: dict[str, Any], service: str):
    rendered["services"][service]["volumes"] = [
        {"source": "/srv/fermplot/uploads", "target": UPLOADS}
    ]
    with pytest.raises(AssertionError, match=f"does not mount {STORAGE_PARENT}"):
        check_worker_compose.verify_shared_storage(rendered)


@pytest.mark.parametrize("service", BACKEND_SERVICES)
def test_uploads_outside_the_shared_parent_are_refused(rendered: dict[str, Any], service: str):
    rendered["services"][service]["environment"]["UPLOAD_STORAGE_DIR"] = "/app/uploads"
    with pytest.raises(AssertionError, match="outside the shared"):
        check_worker_compose.verify_shared_storage(rendered)


@pytest.mark.parametrize("service", BACKEND_SERVICES)
def test_a_missing_backend_service_is_refused(rendered: dict[str, Any], service: str):
    del rendered["services"][service]
    with pytest.raises(KeyError, match=service):
        check_worker_compose.verify_shared_storage(rendered)


def test_the_connection_budget_is_enforced(rendered: dict[str, Any]):
    rendered["services"]["backend"]["environment"]["POOL_SIZE"] = "80"
    with pytest.raises(AssertionError, match="available after the operator reserve"):
        check_worker_compose.verify(rendered)


@pytest.mark.parametrize("service, name", [("worker", "worker"), ("db", "database")])
def test_services_that_receive_the_api_signing_key_are_refused(rendered, service, name):
    rendered["services"][service]["environment"]["JWT_SECRET"] = "fixture-session-key"
    with pytest.raises(AssertionError, match=rf"the {name} received"):
        check_worker_compose.verify(rendered)


def test_a_worker_without_the_release_tag_is_refused(rendered: dict[str, Any]):
    del rendered["services"]["worker"]["environment"]["IMAGE_TAG"]
    with pytest.raises(AssertionError, match="records IMAGE_TAG"):
        check_worker_compose.verify(rendered)


def test_a_database_whose_pgdata_renders_unset_is_refused(rendered: dict[str, Any]):
    rendered["services"]["db"]["environment"]["PGDATA"] = None
    with pytest.raises(AssertionError, match="postgres image's data directory"):
        check_worker_compose.verify(rendered)


def test_a_worker_without_a_stop_grace_period_is_refused(rendered: dict[str, Any]):
    del rendered["services"]["worker"]["stop_grace_period"]
    with pytest.raises(AssertionError, match="before it can requeue"):
        check_worker_compose.verify(rendered)


@pytest.mark.parametrize("bound", ["mem_limit", "memswap_limit"])
def test_a_production_worker_without_a_memory_bound_is_refused(rendered, bound):
    del rendered["services"]["worker"][bound]
    with pytest.raises(AssertionError, match="take the host's memory"):
        check_worker_compose.verify(rendered)


def test_development_does_not_require_a_worker_memory_bound(rendered):
    del rendered["services"]["worker"]["mem_limit"]
    assert "Development" in check_worker_compose.verify(rendered, production=False)


@pytest.mark.parametrize("binding", [{}, {"host_ip": "::"}, {"host_ip": "192.0.2.1"}])
def test_development_rejects_non_loopback_ports(rendered, binding):
    rendered["services"]["frontend"]["ports"] = [{"published": "3100", **binding}]
    with pytest.raises(AssertionError, match="frontend publishes port 3100 outside loopback"):
        check_worker_compose.verify(rendered, production=False)


def test_development_rejects_an_ephemeral_wildcard_port(rendered):
    rendered["services"]["frontend"]["ports"] = [{"target": 3000}]
    with pytest.raises(AssertionError, match="frontend publishes port 3000 outside loopback"):
        check_worker_compose.verify(rendered, production=False)


def test_a_production_service_without_a_restart_policy_is_refused(rendered):
    del rendered["services"]["frontend"]["restart"]
    with pytest.raises(AssertionError, match="frontend would stay down after a host reboot"):
        check_worker_compose.verify(rendered)


def test_a_frontend_on_a_routed_network_is_refused(rendered):
    rendered["services"]["frontend"]["networks"]["fermplot_network"] = None
    with pytest.raises(AssertionError, match=r"instance metadata via \['fermplot_network'\]"):
        check_worker_compose.verify(rendered)


def test_a_worker_sharing_a_network_with_the_backend_is_refused(rendered):
    rendered["services"]["worker"]["networks"]["fermplot_network"] = None
    with pytest.raises(AssertionError, match=r"shares \['fermplot_network'\] with the backend"):
        check_worker_compose.verify(rendered)


def test_a_worker_without_a_network_path_to_postgres_is_refused(rendered):
    del rendered["services"]["db"]["networks"]["worker_network"]
    with pytest.raises(AssertionError, match="no network in common with Postgres"):
        check_worker_compose.verify(rendered)


def test_a_worker_on_a_routed_network_is_refused(rendered):
    del rendered["networks"]["worker_network"]["internal"]
    with pytest.raises(AssertionError, match=r"worker reaches .* via \['worker_network'\]"):
        check_worker_compose.verify(rendered)


def test_development_does_not_require_an_isolated_frontend(rendered):
    rendered["services"]["frontend"]["networks"] = {"fermplot_network": None}
    assert "Development" in check_worker_compose.verify(rendered, production=False)


@pytest.mark.parametrize(
    "logging",
    [
        None,
        {"driver": "json-file"},
        {"driver": "json-file", "options": {"max-size": "10m"}},
        {"driver": "syslog", "options": {"max-size": "10m", "max-file": "3"}},
    ],
)
def test_a_production_service_with_unbounded_logs_is_refused(rendered, logging):
    rendered["services"]["nginx"] = {"restart": "unless-stopped", "logging": logging}
    with pytest.raises(AssertionError, match="^nginx would log to the root volume without bound"):
        check_worker_compose.verify(rendered)


def test_development_does_not_require_bounded_logs(rendered):
    del rendered["services"]["frontend"]["logging"]
    assert "Development" in check_worker_compose.verify(rendered, production=False)


@pytest.mark.parametrize(
    "command",
    [
        ["python", "-m", "app.workers"],
        ["sh", "-c", "exec python -m app.workers"],
        ["/app/drop-owner-credentials.sh", "python", "-m", "app.ingest"],
    ],
)
def test_a_worker_that_keeps_the_owner_credentials_is_refused(rendered, command):
    rendered["services"]["worker"]["command"] = command
    with pytest.raises(AssertionError, match="owner's database credentials"):
        check_worker_compose.verify(rendered, production=False)


@pytest.mark.parametrize("entrypoint", [None, [], ["python", "-m", "uvicorn", "app.main:app"]])
def test_a_backend_that_skips_the_entrypoint_is_refused(rendered, entrypoint):
    rendered["services"]["backend"]["entrypoint"] = entrypoint
    with pytest.raises(AssertionError, match="owner's database credentials"):
        check_worker_compose.verify(rendered, production=False)
