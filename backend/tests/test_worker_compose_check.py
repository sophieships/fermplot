"""Contract tests for the deployment check (scripts/check-worker-compose.py)."""

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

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
BACKEND_SERVICES = ("backend", "worker", "response-runtime")


def _service(command: list[str]) -> dict[str, Any]:
    return {
        "image": "ghcr.io/example/fermplot-backend:pinned",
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
    worker = _service(["python", "-m", "app.workers"])
    worker["environment"] |= {"POOL_SIZE": "2", "POOL_MAX_OVERFLOW": "1"}
    config = {
        "services": {
            "backend": _service(["python", "-m", "uvicorn", "app.main:app"]),
            "worker": worker,
            "export-worker": {
                "image": "ghcr.io/example/fermplot-export:pinned",
                "command": ["python", "-m", "app.workers.export_runtime"],
                "init": True,
                "restart": "unless-stopped",
                "profiles": ["exports"],
                "mem_limit": 1024**3,
                "memswap_limit": 1024**3,
                "security_opt": ["seccomp=./docker/export/seccomp.json"],
                "tmpfs": ["/tmp/fermplot-export:rw,nosuid,nodev,size=256m,mode=1777"],
            },
            "response-runtime": _service(["python", "-m", "app.workers.response_runtime"])
            | {"pid": "service:response-pid-holder"},
            "response-pid-holder": {
                "image": "registry.k8s.io/pause:3.10@sha256:" + "0" * 64,
                "restart": "unless-stopped",
            },
            "frontend": {
                "image": "ghcr.io/example/fermplot-frontend:pinned",
                "restart": "unless-stopped",
                "networks": {"frontend_network": None},
            },
        },
        "networks": {
            "fermplot_network": {"name": "fermplot_fermplot_network"},
            "frontend_network": {"name": "fermplot_frontend_network", "internal": True},
        },
    }
    for service in config["services"].values():
        service["logging"] = {
            "driver": "json-file",
            "options": {"max-size": "10m", "max-file": "3"},
        }
    return config


def test_a_shared_storage_parent_passes_and_is_reported(rendered: dict[str, Any]):
    assert check_worker_compose.verify_shared_storage(rendered) == SHARED_SOURCE
    summary = check_worker_compose.verify(rendered)
    assert f"storage parent={SHARED_SOURCE}" in summary
    assert "API=10, worker=3, response-runtime=4, export-worker=2, projected=19" in summary
    assert "server headroom=81" in summary


@pytest.mark.parametrize("service", ["worker", "response-runtime"])
def test_a_service_on_another_storage_parent_is_refused(rendered: dict[str, Any], service: str):
    rendered["services"][service]["volumes"] = [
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


def test_the_runtime_command_must_be_the_response_runtime(rendered: dict[str, Any]):
    rendered["services"]["response-runtime"]["command"] = ["python", "-m", "app.workers"]
    with pytest.raises(AssertionError):
        check_worker_compose.verify(rendered)


def test_a_runtime_outside_the_holder_namespace_is_refused(rendered: dict[str, Any]):
    del rendered["services"]["response-runtime"]["pid"]
    with pytest.raises(AssertionError, match="holder's PID namespace"):
        check_worker_compose.verify(rendered)


def test_an_unpinned_namespace_holder_is_refused(rendered: dict[str, Any]):
    rendered["services"]["response-pid-holder"]["image"] = "registry.k8s.io/pause:3.10"
    with pytest.raises(AssertionError, match="unpinned PID namespace holder"):
        check_worker_compose.verify(rendered)


@pytest.mark.parametrize("setting", ["mem_limit", "memswap_limit"])
def test_the_export_worker_memory_ceiling_is_enforced(rendered, setting):
    rendered["services"]["export-worker"][setting] = 2 * 1024**3
    with pytest.raises(AssertionError):
        check_worker_compose.verify(rendered)


@pytest.mark.parametrize("production", [False, True])
def test_the_default_profile_does_not_budget_an_export_worker(rendered, production):
    del rendered["services"]["export-worker"]
    summary = check_worker_compose.verify(rendered, production=production)
    if production:
        assert "export-worker=0, projected=17" in summary


def test_a_production_service_without_a_restart_policy_is_refused(rendered):
    del rendered["services"]["frontend"]["restart"]
    with pytest.raises(AssertionError, match="frontend would stay down after a host reboot"):
        check_worker_compose.verify(rendered)


def test_a_frontend_on_a_routed_network_is_refused(rendered):
    rendered["services"]["frontend"]["networks"]["fermplot_network"] = None
    with pytest.raises(AssertionError, match=r"instance metadata via \['fermplot_network'\]"):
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
