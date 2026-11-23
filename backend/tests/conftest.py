import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.test_database import (  # noqa: E402
    TestDatabaseConfig as DatabaseConfig,
    apply_test_database_environment,
    copy_test_database,
    derive_worker_database_configs,
    rebuild_template_database,
    own_test_database,
    validate_test_upload_storage_path,
)

pytest_plugins = ["tests.core_selection"]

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


@pytest.fixture
def reset_guarded_database(guarded_database):
    """Return a function that restores the disposable database and uploads to the template."""
    return _reset_database_and_uploads


@pytest.fixture
def backdate_row(guarded_database):
    """Return a function that moves the named timestamp columns of one row ``age`` back.

    The guards make claim and deadline columns immutable or forward-only, so the owner
    role lifts them for this one update. It takes the table exclusively first: lifting
    a trigger locks the table against writers but not against row locks, so a
    heartbeat that has locked the row and goes on to update it would deadlock with
    the update here.
    """
    owner = create_engine(guarded_database.migration_database_url)

    def backdate(table: str, row_id: UUID, age: timedelta, *columns: str) -> None:
        assignments = ", ".join(f"{column} = {column} - :age" for column in columns)
        with owner.begin() as connection:
            connection.execute(text(f"LOCK TABLE {table} IN EXCLUSIVE MODE"))
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
            connection.execute(
                text(f"UPDATE {table} SET {assignments} WHERE id = :id"),
                {"age": age, "id": row_id},
            )
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))

    yield backdate
    owner.dispose()


@pytest.fixture
def rejecting_audit(guarded_database):
    """Make every audit insert raise ``forced audit failure`` until the test ends.

    Request it after any fixture that writes audit rows while setting up.
    """
    owner = create_engine(guarded_database.migration_database_url)
    with owner.begin() as connection:
        connection.execute(
            text("""
            CREATE FUNCTION reject_audit_insert() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'forced audit failure'; END $$;
            CREATE TRIGGER reject_audit_insert BEFORE INSERT ON audit_logs
            FOR EACH ROW EXECUTE FUNCTION reject_audit_insert();
        """)
        )
    try:
        yield
    finally:
        with owner.begin() as connection:
            connection.execute(
                text(
                    "DROP TRIGGER reject_audit_insert ON audit_logs; "
                    "DROP FUNCTION reject_audit_insert()"
                )
            )
        owner.dispose()


@pytest.fixture
def development_db(guarded_database, monkeypatch):
    """Yield a session on the disposable database after the development seed, with auth off."""
    from sqlalchemy.orm import Session

    from app.db.seeds.runner import seed_development

    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            yield db
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def disable_rate_limiting(monkeypatch):
    from app.core.rate_limit import limiter

    monkeypatch.setattr(limiter, "enabled", False)


@pytest.fixture
def jwt_session_mode(monkeypatch):
    """Run the app as a production JWT deployment with workspace enforcement and console mail."""
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("JWT_SECRET", "jwt-session-suite-secret-of-enough-length")
    monkeypatch.setenv("EMAIL_BACKEND", "console")
    monkeypatch.setenv("PUBLIC_APP_URL", "https://beta.example")
    monkeypatch.setenv("ACCESS_REQUEST_NOTIFY_TO", "admin@example.com")
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://app.example")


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
    global _INTEGRATION_RAN  # noqa: PLW0603 - read once by pytest_sessionfinish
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


@pytest.fixture
def write_csv(tmp_path):
    """Write CSV text or a DataFrame to a new file under `tmp_path` and return its path."""

    def write(content) -> str:
        path = tmp_path / f"{uuid4().hex}.csv"
        if isinstance(content, str):
            path.write_text(content, encoding="utf-8")
        else:
            content.to_csv(path, index=False)
        return str(path)

    return write


AMBR_FIXTURES = Path(__file__).parent / "fixtures" / "ambr"


@pytest.fixture
def ambr_station_zip(tmp_path):
    """Pack the AMBR_04 B01 fixture members into a station ZIP under `tmp_path`.

    History members sit under `01/`. `changes` maps a member path to new bytes, or to
    None to leave it out; `order` reorders the member paths before writing.
    """

    def build(changes=None, *, order=None, compression=zipfile.ZIP_DEFLATED) -> Path:
        members = {
            (f"01/{p.name}" if p.name.endswith(".all.csv") else p.name): p.read_bytes()
            for p in sorted(AMBR_FIXTURES.iterdir())
        }
        for member, data in (changes or {}).items():
            if data is None:
                members.pop(member)
            else:
                members[member] = data
        path = tmp_path / f"{uuid4().hex}.zip"
        with zipfile.ZipFile(path, "w", compression) as archive:
            for member in (order or list)(list(members)):
                archive.writestr(member, members[member])
        return path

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
    copy_test_database(target=_INTEGRATION_CONFIG, source=_INTEGRATION_TEMPLATE_CONFIG)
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
def github_api():
    """Start local GitHub REST doubles that answer through a route the test supplies.

    ``route(method, path, headers, body)`` returns ``(status, payload)`` or
    ``(status, payload, headers)``; a dict or list payload is sent as JSON and
    ``None`` answers 404.
    """
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    started = []

    def serve(route):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                status, payload, *extra = route(self.command, self.path, self.headers, body) or (404, b"")
                headers = list(extra[0]) if extra else []
                if not isinstance(payload, bytes):
                    payload = json.dumps(payload).encode()
                    headers.append(("Content-Type", "application/json"))
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = answer

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        started.append((server, thread))
        return f"http://127.0.0.1:{server.server_port}"

    yield serve
    for server, thread in started:
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.fixture
def golden():
    """Compare text with a committed golden file, or rewrite the file when GOLDEN_UPDATE is set."""

    def check(path: Path, actual: str, target: str) -> None:
        if os.getenv("GOLDEN_UPDATE"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(actual.encode())
            return
        expected = path.read_bytes().decode() if path.exists() else None
        assert actual == expected, (
            f"{path.name} differs from the committed golden file; if the change is "
            f"intended, run `make {target}` and commit the result"
        )

    return check
