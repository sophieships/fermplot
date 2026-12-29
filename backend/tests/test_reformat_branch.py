"""Behavior of scripts/reformat-branch: bringing a branch across a formatting commit on main."""

import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "reformat-branch"
# The stand-in formatter: strip trailing blanks.
STRIP = r"perl -pi -e 's/[ \t]+$//' notes.txt plan.txt"
# Keep the developer's global git configuration (hooks, signing) out of the scratch repositories.
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, env=ENV, text=True
    )
    return done.stdout.strip()


def _commit(cwd: Path, message: str, files: dict[str, str]) -> str:
    for name, text in files.items():
        (cwd / name).write_text(text)
    _git(cwd, "add", "-A")
    _git(cwd, "commit", "-q", "-m", message)
    return _git(cwd, "rev-parse", "HEAD")


def _setup(
    tmp_path: Path, reformat: str | None = STRIP, drift: str | None = None
) -> tuple[Path, str]:
    """Main gets a formatting commit F and a later commit; the checked-out branch predates F."""
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, env=ENV)
    subprocess.run(
        ["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True, env=ENV
    )
    _git(work, "config", "user.name", "Test")
    _git(work, "config", "user.email", "test@example.com")
    _commit(work, "base", {"notes.txt": "alpha  \nbeta  \n", "plan.txt": "one  \n"})
    _git(work, "checkout", "-q", "-b", "feature")
    _commit(work, "feature", {"notes.txt": "alpha  \nbeta  \ngamma  \n"})
    _git(work, "checkout", "-q", "main")
    if drift is not None:
        _commit(work, "drift", {"notes.txt": drift})
    subprocess.run(["sh", "-c", STRIP], cwd=work, check=True)
    fmt = _commit(work, "format", {})
    listed = (f"# reformat: {reformat}\n" if reformat else "") + f"{fmt}\n"
    _commit(work, "list the formatting commit", {".git-blame-ignore-revs": listed})
    _commit(work, "later", {"later.txt": "after\n"})
    _git(work, "push", "-q", "origin", "main", "feature")
    _git(work, "checkout", "-q", "feature")
    return work, fmt


def _run(work: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SCRIPT)], cwd=work, capture_output=True, check=False, env=ENV, text=True
    )


def _contains(work: Path, commit: str) -> bool:
    probe = ["git", "-C", str(work), "merge-base", "--is-ancestor", commit, "HEAD"]
    return subprocess.run(probe, check=False, env=ENV).returncode == 0


def test_the_branch_keeps_its_change_formatted_and_contains_main(tmp_path: Path) -> None:
    work, fmt = _setup(tmp_path)
    start = _git(work, "rev-parse", "HEAD")

    result = _run(work)

    assert result.returncode == 0, result.stderr
    assert (work / "notes.txt").read_text() == "alpha\nbeta\ngamma\n"
    assert (work / "plan.txt").read_text() == "one\n"
    assert (work / "later.txt").read_text() == "after\n"
    assert _contains(work, fmt)
    assert _contains(work, "origin/main")
    assert _contains(work, start)
    assert _git(work, "status", "--porcelain") == ""


def test_a_second_run_adds_no_commits(tmp_path: Path) -> None:
    work, _ = _setup(tmp_path)
    _run(work)
    head = _git(work, "rev-parse", "HEAD")

    result = _run(work)

    assert result.returncode == 0, result.stderr
    assert _git(work, "rev-parse", "HEAD") == head


def test_a_drift_conflict_stops_before_formatting_and_a_rerun_finishes(tmp_path: Path) -> None:
    work, fmt = _setup(tmp_path, drift="alpha  \nBETA  \n")

    stopped = _run(work)

    assert stopped.returncode == 3
    assert "just before the formatting commit" in stopped.stderr
    assert not _contains(work, fmt)
    (work / "notes.txt").write_text("alpha  \nBETA  \ngamma  \n")
    _git(work, "add", "notes.txt")
    _git(work, "commit", "-q", "--no-edit")

    finished = _run(work)

    assert finished.returncode == 0, finished.stderr
    assert (work / "notes.txt").read_text() == "alpha\nBETA\ngamma\n"
    assert _contains(work, fmt)


def test_a_command_that_does_not_reproduce_the_formatting_stops(tmp_path: Path) -> None:
    work, _ = _setup(tmp_path, reformat="true")

    result = _run(work)

    assert result.returncode == 4
    assert "plan.txt" in result.stderr


def test_a_listed_commit_without_a_command_stops_before_merging(tmp_path: Path) -> None:
    work, _ = _setup(tmp_path, reformat=None)
    head = _git(work, "rev-parse", "HEAD")

    result = _run(work)

    assert result.returncode == 5
    assert _git(work, "rev-parse", "HEAD") == head
