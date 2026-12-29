"""The pre-commit hook lints exactly the staged backend files, also in a linked worktree."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUFF = Path(sys.executable).with_name("ruff")
UNUSED_IMPORT = "import os\n"
CLOCK_READ = '"""Clock."""\n\nfrom datetime import datetime\n\nSTAMP = datetime.now()\n'


@pytest.fixture(params=["main checkout", "linked worktree"])
def checkout(request, git_repo, tmp_path_factory, tmp_path, monkeypatch):
    """Return a checkout whose commits run the real hook, with its later gates stubbed out."""
    for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"):
        monkeypatch.delenv(name, raising=False)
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
