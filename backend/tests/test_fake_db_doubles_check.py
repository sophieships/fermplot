"""Tests for the fake ORM migration gate."""

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_fake_db_doubles.py"
SOURCE = "backend/tests/nested/test_routes.py"
ALLOWLIST = "backend/fake-db-allowlist.txt"
MOCK_ALLOWLIST = "backend/mock-session-allowlist.txt"


def _write(root: Path, name: str, contents: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)


def _check(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--root", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "source",
    [
        "class FakeRunDB: pass",
        "def fixture():\n    class _FakePhaseQuery: pass",
        "class FakeTestSession: pass",
        "class FakeTestDatabase: pass",
        "from tests.db_doubles import FakeQuery",
        "import db_doubles as doubles",
        "import tests.identity_doubles",
        "from identity_doubles import matches_criterion",
        "from tests import db_doubles as doubles",
        "from .. import identity_doubles as doubles",
        "class Read:\n    def scalar(self, statement): ...",
        "class Rows:\n    async def scalars(self): ...",
        "class AuditStub:\n    def execute(self, statement): ...\n    def flush(self): ...",
        "class Failing:\n    def execute(self, statement): ...\n    def begin_nested(self): ...",
        "class Snapshot:\n    no_autoflush = None\n    def execute(self, statement): ...",
        "class Stub:\n    execute = add = lambda *_: None",
        "class Stub:\n    def query(self, model): ...\n    def commit(self): ...",
        "class Stub:\n    def query(self, model): ...\n    def execute(self, statement): ...",
        "def test():\n    class Stub:\n        execute = rollback = None",
        "class Stub:\n    execute = fetchone = flush = None",
    ],
)
def test_new_fake_orm_double_is_rejected(tmp_path, source):
    _write(tmp_path, SOURCE, source)
    _write(tmp_path, ALLOWLIST, "")

    result = _check(tmp_path)

    assert result.returncode == 1
    assert f"{SOURCE}: use PostgreSQL" in result.stderr


@pytest.mark.parametrize("module", ["db_doubles", "identity_doubles"])
def test_a_shared_double_module_cannot_return(tmp_path, module):
    _write(tmp_path, f"backend/tests/{module}.py", "class FakeQuery: pass")
    _write(tmp_path, ALLOWLIST, "")

    result = _check(tmp_path)

    assert result.returncode == 1
    assert f"backend/tests/{module}.py: use PostgreSQL" in result.stderr


@pytest.mark.parametrize(
    "source",
    [
        "class Cursor:\n    def execute(self, statement): ...\n    def fetchone(self): ...",
        "class Cursor:\n    def __enter__(self): ...\n    def execute(self, statement): ...",
        "class Connection:\n    execute = cursor = commit = rollback = None",
        "class Repository:\n    def add(self, path): ...\n    def commit(self): ...",
        "class BrokenRollback(Session):\n    def rollback(self): ...",
    ],
)
def test_driver_doubles_are_accepted(tmp_path, source):
    _write(tmp_path, SOURCE, source)
    _write(tmp_path, ALLOWLIST, "")

    result = _check(tmp_path)

    assert (result.returncode, result.stderr) == (0, "")


@pytest.mark.parametrize(
    ("source", "table", "rejected"),
    [
        (
            "engine = create_engine('sqlite://')\ntext('CREATE TABLE {} (id INT)')",
            "audit_logs",
            True,
        ),
        ("import sqlite3\nDDL = 'create table if not exists \"{}\" (id text)'", "runs", True),
        ("URL = 'sqlite://'\nDDL = f'CREATE TEMP TABLE {} ({{columns}})'", "run_events", True),
        ("engine = create_engine('sqlite://')\ntext('CREATE TABLE {} (id INT)')", "probes", False),
        ("URL = 'sqlite://'\ntext('CREATE TABLE {} (id INT)')", "audit_logs_copy", False),
        ("engine = create_engine(url)\ntext('CREATE TABLE {} (id uuid)')", "runs", False),
    ],
)
def test_a_sqlite_copy_of_a_production_table_is_rejected(tmp_path, source, table, rejected):
    _write(tmp_path, SOURCE, source.format(table))
    _write(tmp_path, ALLOWLIST, "")

    result = _check(tmp_path)

    assert result.returncode == int(rejected)
    assert (f"{SOURCE}: use PostgreSQL" in result.stderr) == rejected


def test_listed_legacy_files_are_accepted(tmp_path):
    _write(tmp_path, SOURCE, "class FakeRunDB: pass")
    _write(tmp_path, ALLOWLIST, f"# Legacy sites\n\n{SOURCE}\n")

    assert _check(tmp_path).returncode == 0


def test_stale_entries_are_rejected(tmp_path):
    _write(tmp_path, SOURCE, "class FakeTransport: pass")
    _write(tmp_path, ALLOWLIST, f"{SOURCE}\n")

    result = _check(tmp_path)

    assert result.returncode == 1
    assert f"{SOURCE}: delete the stale allowlist entry" in result.stderr


def test_new_allowlist_paths_are_rejected_against_the_base(tmp_path):
    _write(tmp_path, ALLOWLIST, "# Existing allowlist\n")
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", ALLOWLIST], cwd=tmp_path, check=True)
    base = subprocess.check_output(["git", "write-tree"], cwd=tmp_path, text=True).strip()
    _write(tmp_path, SOURCE, "class FakeRunDB: pass")
    _write(tmp_path, ALLOWLIST, f"{SOURCE}\n")

    result = _check(tmp_path, "--base", base)

    assert result.returncode == 1
    assert f"{SOURCE}: delete the new allowlist entry" in result.stderr


@pytest.mark.parametrize(
    "source",
    [
        "db = MagicMock()",
        "session = mock.MagicMock()",
        "def test():\n    mock_db: Any = AsyncMock()",
        "db = SimpleNamespace(execute=lambda *_: None)",
        "pipeline._db = Mock(spec=Session)",
        "IngestionPipeline(MagicMock(spec=Session))",
        "IngestionPipeline(mock.MagicMock(spec_set=orm.Session))",
        "@pytest.fixture\ndef store():\n    return AsyncMock(spec=AsyncSession)",
        "IngestionPipeline(Mock(Session))",
        "client = api_client(db=MagicMock())",
        "client = api_client(scientific_db=SimpleNamespace())",
        "store = MagicMock()\nclient = api_client(db=store)",
        "store.query.return_value.filter.return_value.all.return_value = []",
        "store.scalars.return_value = []",
        "store.execute.side_effect = SQLAlchemyError()",
        "with patch('app.services.runs.log_event'): pass",
        "@mock.patch('app.services.runs.log_event')\ndef test(log): pass",
        "with patch(target='app.services.runs.log_event'): pass",
        "@patch(new=stub, target='app.services.runs.log_event')\ndef test(): pass",
        "from app.services import runs\nwith patch.object(runs, 'log_event'): pass",
        "import app.services.runs as runs\nwith mock.patch.object(runs, 'log_event'): pass",
        "import app.services.runs\nwith patch.object(app.services.runs, 'log_event'): pass",
        "from app.services.runs import Runs\n@patch.object(Runs, 'load')\ndef test(load): pass",
        "from app.services import runs\nwith patch.object(target=runs, attribute='log'): pass",
        "client = api_client(db=object())",
        "session = object()",
        "store = object()\nclient = api_client(scientific_db=store)",
    ],
)
def test_a_mocked_session_or_application_name_is_rejected(tmp_path, source):
    _write(tmp_path, SOURCE, source)
    _write(tmp_path, ALLOWLIST, "")
    _write(tmp_path, MOCK_ALLOWLIST, "")

    rejected = _check(tmp_path)
    _write(tmp_path, MOCK_ALLOWLIST, f"{SOURCE}\n")
    listed = _check(tmp_path)

    assert rejected.returncode == 1
    assert f"{SOURCE}: use PostgreSQL or call the code without mocking" in rejected.stderr
    assert (listed.returncode, listed.stderr) == (0, "")


@pytest.mark.parametrize(
    "source",
    [
        "def test_total():\n    assert add([1, 2]) == 3",
        "db = Session()\nclient = api_client(db=db)",
        "with SessionLocal() as db:\n    rows = db.query(Run).all()",
        "run = SimpleNamespace(id=1)\nhandler = MagicMock(return_value=run)",
        "api.session = Mock()",
        "monkeypatch.setattr('app.services.runs.TIMEOUT_SECONDS', 0)",
        "monkeypatch.setattr(run_export, 'BUNDLE_MAX_BYTES', 4096)",
        "monkeypatch.setattr('app.services.runs.utc_now', lambda: NOW)",
        "with patch('app.core.mail.send_email'): pass",
        "with patch(target='app.core.mail.send_email'): pass",
        "request = MagicMock(spec=Request)",
        "with patch('app.services.jobs.utc_now'): pass",
        "with patch('app.workers.export.subprocess.run'): pass",
        "with patch('requests.get'): pass",
        "with patch.object(requests, 'get'): pass",
        "with patch.object(requests.Session, 'request'): pass",
        "from app.services import jobs\nwith patch.object(jobs, 'utc_now'): pass",
        "import app\n@pytest.mark.integration\n@patch.object(app.runs, 'log')\ndef test(log): pass",
        "sentinel = object()",
        "write_channels(Session(), run_id, [])",
        "@pytest.mark.integration\ndef test():\n    with patch('app.services.runs.log'): pass",
        "@pytest.mark.integration\n@patch('app.services.runs.log')\ndef test(log): pass",
        "pytestmark = [pytest.mark.integration]\nwith patch('app.services.runs.log'): pass",
    ],
)
def test_real_sessions_boundaries_and_monkeypatched_limits_are_accepted(tmp_path, source):
    _write(tmp_path, SOURCE, source)
    _write(tmp_path, ALLOWLIST, "")

    result = _check(tmp_path)

    assert (result.returncode, result.stderr) == (0, "")


def test_the_mock_allowlist_only_shrinks_and_cannot_cover_a_fake_orm_double(tmp_path):
    _write(tmp_path, ALLOWLIST, "")
    _write(tmp_path, MOCK_ALLOWLIST, "# Existing allowlist\n")
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "backend"], cwd=tmp_path, check=True)
    base = subprocess.check_output(["git", "write-tree"], cwd=tmp_path, text=True).strip()
    _write(tmp_path, MOCK_ALLOWLIST, f"{SOURCE}\n")

    _write(tmp_path, SOURCE, "db = MagicMock()")
    grown = _check(tmp_path, "--base", base)
    _write(tmp_path, SOURCE, "class FakeRunDB: pass")
    fake = _check(tmp_path)

    assert grown.returncode == fake.returncode == 1
    assert f"{SOURCE}: delete the new allowlist entry" in grown.stderr
    assert f"{SOURCE}: use PostgreSQL or a unit test without a fake ORM" in fake.stderr
    assert f"{SOURCE}: delete the stale allowlist entry" in fake.stderr
