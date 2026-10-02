import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.test_database import (  # noqa: E402
    TestDatabaseConfig as DatabaseConfig,
    apply_test_database_environment,
    clone_test_database,
    derive_worker_database_configs,
    rebuild_template_database,
    own_test_database,
    validate_test_upload_storage_path,
)

_DUMMY_DATABASE_URL = "postgresql+psycopg://test:test@localhost:5532/test"
_CONFIGURED_UPLOAD_PATH = os.getenv("FERMPLOT_TEST_UPLOAD_STORAGE_DIR")
if _CONFIGURED_UPLOAD_PATH:
    _UPLOAD_DIRECTORY = None
    _UPLOAD_PATH = validate_test_upload_storage_path(_CONFIGURED_UPLOAD_PATH)
    _UPLOAD_PATH.mkdir(parents=True, exist_ok=True)
else:
    _UPLOAD_DIRECTORY = tempfile.TemporaryDirectory(prefix="fermplot-test-uploads-")
    _UPLOAD_PATH = Path(_UPLOAD_DIRECTORY.name).resolve()
_INTEGRATION_CONFIG: DatabaseConfig | None = None
_INTEGRATION_TEMPLATE_CONFIG: DatabaseConfig | None = None
_INTEGRATION_RAN = False
_DATABASE_OWNERSHIP = ExitStack()
_BASE_INTEGRATION_CONFIG: DatabaseConfig | None = None

# Unit-test collection must not inherit either runtime credential. Integration
# execution installs only the pair that passed the explicit safety guard.
if os.getenv("TEST_DATABASE_URL") or os.getenv("TEST_MIGRATION_DATABASE_URL"):
    _BASE_INTEGRATION_CONFIG = apply_test_database_environment()
    _INTEGRATION_CONFIG, _INTEGRATION_TEMPLATE_CONFIG = derive_worker_database_configs(
        _BASE_INTEGRATION_CONFIG,
        os.getenv("PYTEST_XDIST_WORKER"),
    )
    os.environ.update(_INTEGRATION_CONFIG.child_environment())
else:
    os.environ["DATABASE_URL"] = _DUMMY_DATABASE_URL
    os.environ.pop("MIGRATION_DATABASE_URL", None)

# Upload modules resolve these at import time, so ambient paths must be replaced
# before any application module can observe them.
os.environ["UPLOAD_STORAGE_DIR"] = str(_UPLOAD_PATH)


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    """Acquire ownership before xdist can start a destructive worker fixture."""
    if _BASE_INTEGRATION_CONFIG is not None and not session.config.option.collectonly:
        _DATABASE_OWNERSHIP.enter_context(own_test_database(_BASE_INTEGRATION_CONFIG))


def pytest_unconfigure(config):
    """Release database ownership after workers and session cleanup finish."""
    _DATABASE_OWNERSHIP.close()


@pytest.fixture(scope="session")
def migrated_database_template():
    if _INTEGRATION_CONFIG is None:
        pytest.skip(
            "Explicit TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL are "
            "required for integration tests"
        )
    assert _INTEGRATION_TEMPLATE_CONFIG is not None
    rebuild_template_database(_INTEGRATION_TEMPLATE_CONFIG)
    for label, command in (
        ("migrate", [sys.executable, "-m", "alembic", "upgrade", "head"]),
        ("repair app role", [sys.executable, "-m", "app.db.app_role"]),
        (
            "seed metric catalog",
            [sys.executable, "-m", "app.db.seeds.runner", "metrics"],
        ),
    ):
        completed = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=_INTEGRATION_TEMPLATE_CONFIG.child_environment(),
            check=False,
        )
        if completed.returncode != 0:
            pytest.fail(
                f"Failed to {label} disposable test template "
                f"(exit {completed.returncode})"
            )
    engine = create_engine(_INTEGRATION_TEMPLATE_CONFIG.database_url)
    try:
        with engine.connect():
            pass
    except OperationalError as exc:
        pytest.fail(f"Configured test database is not available: {exc}")
    finally:
        engine.dispose()
    return _INTEGRATION_TEMPLATE_CONFIG


@pytest.fixture(scope="session")
def requires_postgres(migrated_database_template):
    return True


@pytest.fixture
def guarded_database(requires_postgres):
    """Expose only the validated owner/app URL pair to PostgreSQL tests."""
    assert _INTEGRATION_CONFIG is not None
    return _INTEGRATION_CONFIG


@pytest.fixture(autouse=True)
def disable_rate_limiting(monkeypatch):
    from app.core.rate_limit import limiter

    monkeypatch.setattr(limiter, "enabled", False)


@pytest.fixture(autouse=True)
def reject_postgres_from_non_integration_tests(request, monkeypatch):
    """Fail any PostgreSQL connection that is not explicitly integration-marked."""
    if request.node.get_closest_marker("integration") is not None:
        yield
        return

    def reject_connection(*args, **kwargs):
        pytest.fail(
            "PostgreSQL connections require the integration marker and guarded URLs"
        )

    monkeypatch.setattr(psycopg, "connect", reject_connection)
    yield


@pytest.fixture(autouse=True)
def disposable_integration_state(request):
    """Recreate schema and upload state before every integration case."""
    global _INTEGRATION_RAN
    if request.node.get_closest_marker("integration") is None:
        yield
        return
    if _INTEGRATION_CONFIG is None:
        yield
        return

    request.getfixturevalue("migrated_database_template")
    _INTEGRATION_RAN = True
    _reset_database_and_uploads()
    yield
    _clear_uploads()


@pytest.fixture(scope="session")
def client():
    try:
        import magic  # noqa: F401
    except ImportError as exc:
        pytest.skip(f"libmagic not available: {exc}")
    from app.main import app

    return TestClient(app)


@pytest.fixture
def principal_factory():
    """Build principals with an optional active workspace membership."""
    from app.schemas.auth import Principal, WorkspaceAccess

    def build(
        role: str | None = None,
        *,
        display_name: str = "tester",
        principal_type: str = "service",
        roles: list[str] | None = None,
        workspace_id: UUID | None = None,
        workspace_slug: str = "lab",
        workspace_name: str = "Lab",
        in_workspaces: bool = False,
        **fields,
    ):
        workspace = (
            WorkspaceAccess(
                id=workspace_id or uuid4(),
                slug=workspace_slug,
                name=workspace_name,
                role=role,
            )
            if role is not None
            else None
        )
        if in_workspaces and workspace is not None:
            fields.setdefault("workspaces", [workspace])
        return Principal(
            id=fields.pop("id", None) or uuid4(),
            display_name=display_name,
            principal_type=principal_type,
            roles=["admin"] if roles is None else roles,
            active_workspace=workspace,
            **fields,
        )

    return build


@pytest.fixture
def http_request():
    """Build ASGI requests for handlers exercised without a transport."""
    from fastapi import Request

    def build(
        method: str = "GET",
        path: str = "/",
        *,
        headers: list[tuple[bytes, bytes]] | None = None,
        client_ip: str = "127.0.0.1",
        **state,
    ) -> "Request":
        request = Request(
            {
                "type": "http",
                "method": method,
                "path": path,
                "headers": headers or [],
                "query_string": b"",
                "client": (client_ip, 12345),
                "server": ("testserver", 80),
                "scheme": "http",
            }
        )
        for name, value in state.items():
            setattr(request.state, name, value)
        return request

    return build


def _returning(value):
    # A default argument would become a FastAPI parameter and be deep-copied per request.
    def dependency():
        return value

    return dependency


@pytest.fixture
def api_client():
    """Build test clients whose dependency overrides are removed on teardown."""
    from app.core.auth import require_auth
    from app.core.authorization import get_authorization_context
    from app.db.database import get_db, get_scientific_db
    from app.main import app

    restore = dict(app.dependency_overrides)
    stack = ExitStack()

    def build(
        *,
        principal=None,
        db=None,
        scientific_db=None,
        authorization=None,
        overrides=None,
        client=None,
        lifespan: bool = True,
        **client_options,
    ) -> TestClient:
        named = {
            require_auth: principal,
            get_db: db,
            get_scientific_db: scientific_db,
            get_authorization_context: authorization,
        }
        for dependency, value in named.items():
            if value is not None:
                app.dependency_overrides[dependency] = _returning(value)
        for dependency, value in (overrides or {}).items():
            app.dependency_overrides[dependency] = value
        if client is not None:
            return client
        test_client = TestClient(app, **client_options)
        return stack.enter_context(test_client) if lifespan else test_client

    try:
        yield build
    finally:
        try:
            stack.close()
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(restore)


def pytest_sessionfinish(session, exitstatus):
    """Leave guarded integration resources at their documented clean baseline."""
    if os.getenv("FERMPLOT_ACCEPTANCE_FAIL_ON_SKIP") == "1":
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        skipped = reporter.stats.get("skipped", []) if reporter is not None else []
        if skipped and exitstatus == 0:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            reporter.write_line(
                f"Acceptance profile rejected {len(skipped)} skipped test(s).",
                red=True,
            )
    if _INTEGRATION_RAN and _INTEGRATION_CONFIG is not None:
        _reset_database_and_uploads()
    if _UPLOAD_DIRECTORY is not None:
        _UPLOAD_DIRECTORY.cleanup()


def _reset_database_and_uploads() -> None:
    from app.db.database import engine

    engine.dispose()
    assert _INTEGRATION_CONFIG is not None
    assert _INTEGRATION_TEMPLATE_CONFIG is not None
    clone_test_database(_INTEGRATION_CONFIG, _INTEGRATION_TEMPLATE_CONFIG)
    _clear_uploads()


def _clear_uploads() -> None:
    shutil.rmtree(_UPLOAD_PATH, ignore_errors=True)
    _UPLOAD_PATH.mkdir(parents=True, exist_ok=True)


@pytest.fixture(scope="session")
def assert_synthetic_baseline():
    """Check physical rows and exported columns against committed family fixtures."""
    import json
    import math

    from tests.scientific_regression.profile import BACKEND, load_profile

    truths = (
        json.loads((BACKEND / artifact.path).read_text())
        for case in load_profile().cases if case.kind == "preview"
        for artifact in case.artifacts if artifact.path.endswith(".truth.json")
    )
    expected = {
        truth["model_key"]: {metric for group in truth["series_groups"] for metric in group["metrics"]}
        for truth in truths
    }

    def check(sim, model_key, *, signed_columns=("Specific Growth Rate (1/h)",), minimum=-1e-9):
        grouped = {metric for group in sim.series_groups for metric in group["metrics"]}
        assert grouped == expected[model_key]
        assert grouped | set(sim.assay_plan) | {"Time (h)"} <= sim.rows[0].keys()
        for row in sim.rows:
            for column, value in row.items():
                assert math.isfinite(value), (column, row["Time (h)"], value)
                if column not in signed_columns:
                    assert value >= minimum, (column, row["Time (h)"], value)
        assert sim.balance["carbon_closure_fraction"] <= 0.03
        audit = sim.balance["clean_trajectory_carbon_audit"]
        assert audit["closure_fraction"] <= 0.03
        assert audit["input_carbon_mol"] > 0.0

    return check


@pytest.fixture
def admission_github():
    """Serve mutable, paginated GitHub evidence for the read-only admission command."""
    import copy
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlsplit

    repo = "sophieships/fermplot-redesign"
    head = "a" * 40
    run = {
        "id": 20, "head_sha": head, "head_branch": "feature", "event": "pull_request",
        "path": ".github/workflows/ci.yml", "head_repository": {"full_name": repo},
        "pull_requests": [{"number": 7, "head": {"sha": head}}],
        "status": "completed", "conclusion": "success", "run_attempt": 1,
        "html_url": "https://github.test/run/20",
        "created_at": "2026-10-01T10:00:00Z", "run_started_at": "2026-10-01T10:00:00Z",
    }
    served = {
        "repo": repo, "head": head, "calls": [], "pull_reads": 0,
        "pull": {
            "state": "open", "merged": False, "draft": False, "labels": [],
            "head": {"sha": head, "repo": {"full_name": repo}},
            "base": {"sha": "b" * 40, "ref": "main", "repo": {"full_name": repo}},
        },
        "runs": [run], "statuses": [], "errors": {}, "raw": {},
        "jobs": [{"id": 30, "run_id": 20, "head_sha": head, "name": "CI success",
                  "status": "completed", "conclusion": "success"}],
        "main_runs": [dict(run, id=10, head_sha="b" * 40, head_branch="main", event="push",
                           html_url="https://github.test/run/10")],
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            served["calls"].append((self.command, self.path))
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query)
            path = parsed.path
            error = served["errors"].get(self.path, served["errors"].get(path))
            if error:
                self.send_error(error)
                return
            key = None
            if path in served["raw"]:
                body = served["raw"][path]
            elif path.endswith("/pulls/7"):
                served["pull_reads"] += 1
                body = served.get("final_pull", served["pull"]) if served["pull_reads"] > 1 \
                    else served["pull"]
            elif path.endswith("/actions/workflows/ci.yml/runs"):
                if query.get("branch") == ["main"]:
                    body = served["main_runs"]
                    if query.get("status") == ["completed"]:
                        body = [run for run in body if run["status"] == "completed"]
                else:
                    body = served["runs"]
                key = "workflow_runs"
            elif path.endswith("/jobs"):
                run_id = int(path.split("/")[-2])
                body = served.get("jobs_by_run", {}).get(run_id, served["jobs"])
                key = "jobs"
            elif "/attempts/" in path:
                body = served["attempts"][int(path.rsplit("/", 1)[1])]
            elif "/actions/runs/" in path:
                body = served.get("current_run") or next(
                    run for run in served["runs"] if run["id"] == int(path.rsplit("/", 1)[1])
                )
            elif path.endswith("/statuses"):
                body = served["statuses"]
            else:
                self.send_error(404)
                return
            body = copy.deepcopy(body)
            if isinstance(body, list):
                page = int(query.get("page", [1])[0])
                start = (page - 1) * 100
                batch = body[start:start + 100]
                body = {"total_count": len(body), key: batch} if key else batch
            payload = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self):
            served["calls"].append((self.command, self.path))
            self.send_error(405)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    served["url"] = f"http://127.0.0.1:{server.server_port}"
    try:
        yield served
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
