"""Tests for the session-commit gate (scripts/check_session_commits.py)."""

import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_session_commits.py"
SPEC = importlib.util.spec_from_file_location("check_session_commits", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
check_session_commits = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = check_session_commits
SPEC.loader.exec_module(check_session_commits)

LISTED = """
class Worker:
    def fence(self):
        self._db.commit()
"""


def _tree(tmp_path: Path, files: dict[str, str], allowlist: str) -> Path:
    for relative, source in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    (tmp_path / check_session_commits.ALLOWLIST).write_text(allowlist)
    return tmp_path


def _check(root: Path) -> int:
    return check_session_commits.main(["--root", str(root)])


def test_a_listed_commit_passes(tmp_path):
    root = _tree(
        tmp_path,
        {"backend/app/workers/fence.py": LISTED},
        "# workers\nbackend/app/workers/fence.py::Worker.fence\n",
    )

    assert _check(root) == 0


def test_a_new_unlisted_commit_fails(tmp_path, capsys):
    root = _tree(
        tmp_path,
        {
            "backend/app/workers/fence.py": LISTED,
            "backend/app/api/endpoints/things.py": "def create(session):\n    session.commit()\n",
        },
        "backend/app/workers/fence.py::Worker.fence\n",
    )

    assert _check(root) == 1
    assert "backend/app/api/endpoints/things.py::create" in capsys.readouterr().err


def test_a_second_commit_in_a_listed_function_fails(tmp_path):
    root = _tree(
        tmp_path,
        {
            "backend/app/workers/fence.py": LISTED.replace(
                "commit()", "commit()\n        self._db.commit()"
            )
        },
        "backend/app/workers/fence.py::Worker.fence\n",
    )

    assert _check(root) == 1


def test_a_stale_entry_fails(tmp_path, capsys):
    root = _tree(
        tmp_path,
        {"backend/app/workers/fence.py": LISTED},
        "backend/app/workers/fence.py::Worker.fence\nbackend/app/workers/gone.py::moved\n",
    )

    assert _check(root) == 1
    assert "backend/app/workers/gone.py::moved" in capsys.readouterr().err


def test_an_entry_listed_more_often_than_it_commits_fails(tmp_path):
    root = _tree(
        tmp_path,
        {"backend/app/workers/fence.py": LISTED},
        "backend/app/workers/fence.py::Worker.fence\n" * 2,
    )

    assert _check(root) == 1


def test_a_runner_commit_passes_unlisted(tmp_path):
    root = _tree(
        tmp_path,
        {
            "backend/app/services/command_transactions.py": (
                "def execute_bounded_command(db, handler):\n    handler()\n    db.commit()\n"
            )
        },
        "",
    )

    assert _check(root) == 0


def test_a_commit_nested_in_a_runner_is_keyed_by_its_own_function(tmp_path, capsys):
    root = _tree(
        tmp_path,
        {
            "backend/app/services/command_transactions.py": (
                "def execute_bounded_command(db, handler):\n"
                "    def inner():\n"
                "        db.commit()\n"
                "    inner()\n"
            )
        },
        "",
    )

    assert _check(root) == 1
    assert "execute_bounded_command.inner" in capsys.readouterr().err


def test_non_session_commits_and_savepoint_releases_pass(tmp_path):
    source = """
def record(journal, db, key, body):
    journal.commit(key, body, replayed=False)
    savepoint = db.begin_nested()
    savepoint.commit()
    with db.begin_nested() as nested:
        nested.commit()
"""
    root = _tree(tmp_path, {"backend/app/mcp/tools.py": source}, "")

    assert _check(root) == 0


def test_a_savepoint_name_in_another_function_does_not_hide_a_commit(tmp_path):
    source = """
def first(db):
    savepoint = db.begin_nested()
    savepoint.commit()

def second(savepoint):
    savepoint.commit()
"""
    root = _tree(tmp_path, {"backend/app/services/things.py": source}, "")

    assert _check(root) == 1


def test_a_commit_in_a_lambda_counts_for_the_enclosing_function(tmp_path, capsys):
    source = "def register(db, hooks):\n    hooks.append(lambda: db.commit())\n"
    root = _tree(tmp_path, {"backend/app/services/things.py": source}, "")

    assert _check(root) == 1
    assert "backend/app/services/things.py::register" in capsys.readouterr().err


BEGIN_BLOCKS = """
def mark(engine):
    with engine.begin() as connection:
        connection.execute("select 1")

def apply(engine):
    with Session(engine) as db, db.begin():
        db.execute("select 1")
"""


def test_an_unlisted_begin_block_fails(tmp_path, capsys):
    root = _tree(tmp_path, {"backend/app/services/things.py": BEGIN_BLOCKS}, "")

    assert _check(root) == 1
    err = capsys.readouterr().err
    assert "backend/app/services/things.py::mark" in err
    assert "backend/app/services/things.py::apply" in err


def test_a_listed_begin_block_passes(tmp_path):
    root = _tree(
        tmp_path,
        {"backend/app/services/things.py": BEGIN_BLOCKS},
        "backend/app/services/things.py::apply\nbackend/app/services/things.py::mark\n",
    )

    assert _check(root) == 0


def test_the_repository_passes():
    assert _check(REPO_ROOT) == 0
