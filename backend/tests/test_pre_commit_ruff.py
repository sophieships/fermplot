"""The pre-commit hook lints exactly the staged backend files, also in a linked worktree."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

ROOT = Path(__file__).resolve().parents[2]
RUFF = Path(sys.executable).with_name("ruff")
UNUSED_IMPORT = "import os\n"
CLOCK_READ = '"""Clock."""\n\nfrom datetime import datetime\n\nSTAMP = datetime.now()\n'


def _contents(root: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.fixture
def calling_repository(tmp_path_factory, monkeypatch):
    """Return a repository that the environment names, as Git does for a hook's children."""
    root = tmp_path_factory.mktemp("caller")
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, env=env)
    (root / "staged.txt").write_text("staged\n")
    subprocess.run(["git", "add", "."], cwd=root, check=True, env=env)
    monkeypatch.setenv("GIT_DIR", str(root / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(root))
    monkeypatch.setenv("GIT_INDEX_FILE", str(root / ".git/index"))
    return root


@pytest.fixture(params=["main checkout", "linked worktree"])
def checkout(request, git_repo, tmp_path_factory, tmp_path):
    """Return a checkout whose commits run the real hook, with its later gates stubbed out."""
    for name in (
        ".githooks/pre-commit",
        ".repo-gates.toml",
        "backend/pyproject.toml",
        "backend/ruff-clock.toml",
        "backend/ruff-engines.toml",
    ):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        shutil.copy2(ROOT / name, tmp_path / name)
    (tmp_path / ".githooks/repo-gates-python.sh").write_text("REPO_GATES_PY=true\n")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/check_doc_style.py").touch()
    (tmp_path / ".gitignore").write_text(".venv/\n")
    git_repo("add", ".")
    git_repo("commit", "-q", "-m", "hook")
    git_repo("config", "core.hooksPath", ".githooks")
    root = tmp_path
    if request.param == "linked worktree":
        root = tmp_path_factory.mktemp("linked") / "checkout"
        git_repo("worktree", "add", "-q", "-b", "linked", str(root))
    # Without a ty beside it, the hook skips the type check.
    tools = root / "backend/.venv/bin"
    tools.mkdir(parents=True)
    (tools / "ruff").symlink_to(RUFF)
    return root


def _commit(checkout: Path, files: dict[str, str]) -> subprocess.CompletedProcess[str]:
    for name, content in files.items():
        path = checkout / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    subprocess.run(["git", "add", "--", *files], cwd=checkout, check=True)
    return subprocess.run(
        ["git", "commit", "-m", "change"],
        cwd=checkout,
        check=False,
        capture_output=True,
        text=True,
        env=os.environ | {"LC_ALL": "C"},
    )


@pytest.mark.parametrize(
    "root_files",
    [{}, {"scripts/tool.py": UNUSED_IMPORT}],
    ids=["backend-only", "with-root-script"],
)
def test_the_hook_lints_staged_backend_files(checkout, root_files):
    clean = _commit(checkout, {"backend/tests/test_clean.py": '"""Clean."""\n', **root_files})
    assert clean.returncode == 0, clean.stdout + clean.stderr

    refused = _commit(
        checkout,
        {
            "backend/tests/test_unused.py": UNUSED_IMPORT,
            "backend/app/clock_read.py": CLOCK_READ,
            **{name: content + "import sys\n" for name, content in root_files.items()},
        },
    )

    assert refused.returncode == 1
    report = refused.stdout + refused.stderr
    assert "F401" in report and "tests/test_unused.py" in report
    assert "TID251" in report and "app/clock_read.py" in report
    assert "tool.py" not in report


def test_the_hook_ignores_unstaged_backend_edits(checkout):
    (checkout / "backend/tests").mkdir()
    (checkout / "backend/tests/test_unstaged.py").write_text(UNUSED_IMPORT)

    committed = _commit(checkout, {"backend/scripts/tool.py": '"""Clean."""\n'})

    assert committed.returncode == 0, committed.stdout + committed.stderr


def test_an_inherited_repository_is_left_untouched(calling_repository, request):
    before = _contents(calling_repository)
    git = request.getfixturevalue("git_repo")
    checkout = request.getfixturevalue("tmp_path")

    committed = _commit(checkout, {"backend/tool.py": UNUSED_IMPORT})

    assert committed.returncode == 0, committed.stdout + committed.stderr
    assert git("log", "--format=%s") == "change\nbase"
    assert _contents(calling_repository) == before
