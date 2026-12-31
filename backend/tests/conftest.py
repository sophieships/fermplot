import logging
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from datetime import timedelta
from functools import cache
from importlib import import_module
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

# Tests copy os.environ for child processes, and a failing test prints that copy.
for _credential in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
    os.environ.pop(_credential, None)

from app.db.test_database import (  # noqa: E402
    TestDatabaseConfig as DatabaseConfig,
)
from app.db.test_database import (  # noqa: E402
    apply_test_database_environment,
    copy_test_database,
    derive_worker_database_configs,
    own_test_database,
    rebuild_template_database,
)
from tests import database_snapshots  # noqa: E402

# Pytest shows the values in a support module's failed assert only if the module is
# registered before its first import.
pytest.register_assert_rewrite(
    "tests.analysis_plan_support",
    "tests.assay_upload_fixtures",
    "tests.condition_fixtures",
    "tests.curation_fixtures",
    "tests.effects_reference_fixtures",
    "tests.report_publication_fixtures",
)

pytest_plugins = [
    "tests.ci_shards",
    "tests.core_selection",
    "tests.local_io_fixtures",
    "tests.starting_state_report",
]

_DUMMY_DATABASE_URL = "postgresql+psycopg://test:test@localhost:5532/test"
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
os.environ.setdefault("JWT_SECRET", "test-default-signing-secret-of-enough-length")

os.environ["ENV"] = "production"


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    """Acquire ownership before xdist can start a destructive worker fixture."""
    if _BASE_INTEGRATION_CONFIG is not None and not session.config.option.collectonly:
        _DATABASE_OWNERSHIP.enter_context(own_test_database(_BASE_INTEGRATION_CONFIG))


def pytest_unconfigure(config):
    """Release database ownership after workers and session cleanup finish."""
    _DATABASE_OWNERSHIP.close()


@pytest.fixture(scope="session")
def production_app():
    """Import the app, whose middleware keeps the ``ENV`` of its first import.

    Session scope puts the import before any fixture that patches the environment. Tests
    that never ask for the app do not pay for it, and this import by name keeps test
    selection scoped to the tests that use it.
    """
    return import_module("app.main").app


@pytest.fixture
def restarted_app(production_app, monkeypatch):
    """Return a function that runs ``app/main.py`` again and returns the app it builds.

    Its module body reads the environment once, as it does when a server starts. The
    modules it imports stay loaded, so this builds a second app without a new process.
    """
    access_log = logging.getLogger("uvicorn.access")
    monkeypatch.setattr(access_log, "filters", list(access_log.filters))

    return lambda: runpy.run_path(str(PROJECT_ROOT / "app" / "main.py"))["app"]


@pytest.fixture
def restored_logging():
    """Put back the loggers that the worker's and uvicorn's logging setup replaces for the process."""
    loggers = [
        logging.getLogger(name) for name in (None, "uvicorn", "uvicorn.error", "uvicorn.access")
    ]
    before = [(log, log.level, log.propagate, log.handlers[:]) for log in loggers]
    yield
    for log, level, propagate, handlers in before:
        log.setLevel(level)
        log.propagate = propagate
        log.handlers[:] = handlers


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
            pytest.fail(f"Failed to {label} disposable test template (exit {completed.returncode})")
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
def alternate_induction_label(guarded_database):
    """Register a distinct source label for kind-based matching in this test database."""
    label = "IPTG addition"
    engine = create_engine(guarded_database.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE event_kinds SET aliases = array_append(aliases, :alias) "
                    "WHERE code = 'induction'"
                ),
                {"alias": label.casefold()},
            )
    finally:
        engine.dispose()
    return label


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
        pytest.fail("PostgreSQL connections require the integration marker and guarded URLs")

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

    request.getfixturevalue("production_app")
    request.getfixturevalue("migrated_database_template")
    _INTEGRATION_RAN = True
    database_snapshots.start(request)
    yield
    _clear_uploads()


@pytest.fixture(scope="session")
def client(production_app):
    try:
        import magic  # noqa: F401
    except ImportError as exc:
        pytest.skip(f"libmagic not available: {exc}")
    return TestClient(production_app)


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
def validation_client(api_client, principal_factory):
    from sqlalchemy.orm import Session

    actor = principal_factory("viewer")
    return api_client(
        principal=actor, authorization=actor, db=Session(), scientific_db=Session(), lifespan=False
    )


@pytest.fixture
def api_client(production_app):
    """Build test clients whose dependency overrides are removed on teardown."""
    from app.api.admission import get_scientific_db
    from app.auth import get_authorization_context, require_auth
    from app.db.database import get_db

    app = production_app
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


def pytest_sessionfinish():
    """Leave guarded integration resources at their documented clean baseline."""
    database_snapshots.drop_all()
    if _INTEGRATION_RAN and _INTEGRATION_CONFIG is not None:
        _reset_database_and_uploads()
    _UPLOAD_DIRECTORY.cleanup()


def _reset_database_and_uploads(template_config: DatabaseConfig | None = None) -> None:
    from app.db.database import engine

    engine.dispose()
    assert _INTEGRATION_CONFIG is not None
    assert _INTEGRATION_TEMPLATE_CONFIG is not None
    copy_test_database(
        target=_INTEGRATION_CONFIG, source=template_config or _INTEGRATION_TEMPLATE_CONFIG
    )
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
        for case in load_profile().cases
        if case.kind == "preview"
        for artifact in case.artifacts
        if artifact.path.endswith(".truth.json")
    )
    expected = {
        truth["model_key"]: {
            metric for group in truth["series_groups"] for metric in group["metrics"]
        }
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


@pytest.fixture(scope="session")
def cached_backend_graph():
    from test_changed import backend_graph

    return cache(backend_graph)


@pytest.fixture(scope="session")
def cached_frontend_graph():
    from test_changed import frontend_graph

    return cache(frontend_graph)


@pytest.fixture
def use_cached_selection_graphs(monkeypatch, cached_backend_graph, cached_frontend_graph):
    import test_changed

    monkeypatch.setattr(test_changed, "backend_graph", cached_backend_graph)
    monkeypatch.setattr(test_changed, "frontend_graph", cached_frontend_graph)


@pytest.fixture
def effects_prediction_fit(monkeypatch):
    from app.services.effects.fit import model as study_effects
    from tests.effects_reference_fixtures import _fit

    fitted_margins = study_effects.fitted_margins

    def from_inputs(inputs, *, model, numeric=True):
        fitted = []

        def record_fit(design, ols, *args, **kwargs):
            fitted.append((design, ols))
            return fitted_margins(design, ols, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(study_effects, "fitted_margins", record_fit)
            result = _fit(inputs, model=model, numeric=numeric, authored=True)
        (fit,) = fitted
        used = {unit.unit_id for unit in result.units}
        settings = [
            (point.block, tuple(point.levels))
            for point in result.design_points
            if point.unit_id in used
        ]
        return (*fit, settings), result.factors

    return from_inputs


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    """Return a git runner for a new repository in ``tmp_path`` with one base commit on main."""
    # Git exports these to hooks, and any of them would send the commands below to the
    # repository whose hook runs the tests.
    repository_variables = subprocess.run(
        ["git", "rev-parse", "--local-env-vars"], check=True, capture_output=True, text=True
    ).stdout.split()
    for name in repository_variables:
        monkeypatch.delenv(name, raising=False)

    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "ci@example.test")
    git("config", "user.name", "ci")
    (tmp_path / "README.md").write_text("base\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    return git


@pytest.fixture
def source_preview_worker():
    from threading import Event, Thread

    from app.db.database import DATABASE_URL
    from app.workers.attempt_updates import control_engine
    from app.workers.job_loop import KindLoop
    from app.workers.source_preview import SOURCE_PREVIEW_KIND

    stop = Event()
    # The worker poll must not appear in statement counts on the API engine.
    engine = control_engine(DATABASE_URL, "test-source-preview")
    loop = KindLoop(engine, SOURCE_PREVIEW_KIND, exit_process=lambda code: pytest.fail(str(code)))
    thread = Thread(target=loop.run_until_stopped, args=(stop,), kwargs={"poll_seconds": 0.04})
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        engine.dispose()
