"""Tests for scripts/ratchet_guard.py, run against a throwaway git repository."""

import importlib.util
import json
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
BASELINE = "scripts/metrics-baseline.json"
SPEC = importlib.util.spec_from_file_location("metrics_ratchet", SCRIPTS / "metrics_ratchet.py")
assert SPEC is not None and SPEC.loader is not None
metrics_ratchet = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = metrics_ratchet
SPEC.loader.exec_module(metrics_ratchet)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


def write_baseline(repo: Path, **sections: dict) -> None:
    (repo / BASELINE).write_text(json.dumps({"metrics": {}, **sections}, indent=1))


def commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


@contextmanager
def on_main(repo: Path):
    git(repo, "checkout", "-q", "main")
    yield
    commit(repo, "main")
    git(repo, "checkout", "-q", "change")
    git(repo, "merge", "-q", "main")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (tmp_path / "base-copy").mkdir()
    for name in ("metrics_ratchet.py", "ratchet_guard.py"):
        shutil.copy(SCRIPTS / name, repo / "scripts" / name)
        shutil.copy(SCRIPTS / name, tmp_path / "base-copy" / name)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "ci@example.invalid")
    git(repo, "config", "user.name", "CI")
    write_baseline(repo)
    commit(repo, "base")
    git(repo, "checkout", "-q", "-b", "change")
    return repo


def guard(repo: Path, labels: list[str] | None = None) -> subprocess.CompletedProcess[str]:
    script = repo.parent / "base-copy" / "ratchet_guard.py"
    return subprocess.run(
        [sys.executable, str(script), "main", "HEAD", "--labels", json.dumps(labels or [])],
        cwd=repo,
        capture_output=True,
        text=True,
    )


def test_an_unchanged_or_tightened_baseline_passes_the_guard(repo):
    with on_main(repo):
        metrics = {"repo.over_cap_files": 5, "backend.mutation_score": 0.7}
        write_baseline(repo, metrics=metrics, ignore_lists={"knip_ignores": 2})
    assert guard(repo).returncode == 0

    metrics = {"repo.over_cap_files": 4, "backend.mutation_score": 0.75}
    write_baseline(repo, metrics=metrics, ignore_lists={"knip_ignores": 1})
    commit(repo, "tighten")
    result = guard(repo)
    assert result.returncode == 0
    assert result.stdout == "The metrics baseline did not loosen.\n"


BASE = {
    "metrics": {"repo.over_cap_files": 5, "backend.mutation_score": 0.7},
    "ignore_lists": {"knip_ignores": 2},
    "split_groups": {"runs": ["app/runs_a.py", "app/runs_b.py"]},
    "split_file_coupling": {"runs": 0.4},
}


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"metrics": {**BASE["metrics"], "repo.over_cap_files": 6}}, "metric repo.over_cap_files: 5 -> 6"),
        ({"metrics": {**BASE["metrics"], "backend.mutation_score": 0.65}}, "metric backend.mutation_score: 0.7 -> 0.65"),
        ({"metrics": {"backend.mutation_score": 0.7}}, "metric repo.over_cap_files: 5 -> None"),
        ({"ignore_lists": {"knip_ignores": 3}}, "ignore_lists knip_ignores: 2 -> 3"),
        ({"ignore_lists": {}}, "ignore_lists knip_ignores: 2 -> None"),
        ({"split_groups": {"runs": ["app/runs_a.py"]}}, "split_groups runs: changed or dropped"),
        ({"split_file_coupling": {"runs": 0.5}}, "split_file_coupling runs: 0.4 -> 0.5"),
    ],
)
def test_a_loosened_baseline_needs_the_label(repo, change, named):
    with on_main(repo):
        write_baseline(repo, **BASE)
    write_baseline(repo, **{**BASE, **change})
    commit(repo, "loosen")

    refused = guard(repo)
    assert refused.returncode == 1
    assert named in refused.stdout
    assert "Only Sophie applies the `ratchet-loosen` label" in refused.stdout
    assert guard(repo, ["ratchet-loosen"]).returncode == 0


@pytest.mark.parametrize("name", ["metrics_ratchet.py", "ratchet_guard.py"])
def test_editing_a_ratchet_script_needs_the_label(repo, name):
    script = repo / "scripts" / name
    script.write_text(script.read_text() + "\n")
    commit(repo, "edit")

    refused = guard(repo)
    assert refused.returncode == 1
    assert f"rule script changed: scripts/{name}" in refused.stdout
    assert guard(repo, ["ratchet-loosen"]).returncode == 0


def test_main_tightening_after_the_branch_point_is_not_a_loosening(repo):
    with on_main(repo):
        write_baseline(repo, **BASE)
    git(repo, "checkout", "-q", "main")
    write_baseline(repo, **{**BASE, "metrics": {**BASE["metrics"], "repo.over_cap_files": 4}})
    commit(repo, "tighten on main")
    git(repo, "checkout", "-q", "change")
    (repo / "unrelated.txt").write_text("change\n")
    commit(repo, "change")

    assert guard(repo).returncode == 0


def test_a_base_without_a_baseline_has_nothing_to_loosen(repo):
    with on_main(repo):
        (repo / BASELINE).unlink()
    write_baseline(repo, **BASE)
    commit(repo, "add the baseline")

    assert guard(repo).returncode == 0


def test_a_baseline_written_by_tighten_passes_the_guard(repo):
    with on_main(repo):
        write_baseline(repo, **BASE, detail={"over_cap": ["a.py"]}, commit="a" * 40)
    current = {
        "metrics": {"repo.over_cap_files": 4, "backend.mutation_score": 0.6},
        "ignore_lists": {"knip_ignores": 1},
        "split_file_coupling": {"runs": 0.5},
        "detail": {"over_cap": ["b.py"]},
        "commit": "b" * 40,
    }
    baseline = json.loads((repo / BASELINE).read_text())
    (repo / BASELINE).write_text(json.dumps(metrics_ratchet.tighten(current, baseline)))
    commit(repo, "tighten")

    assert guard(repo).returncode == 0


@pytest.mark.parametrize(
    ("change", "constant"),
    [
        ({"metrics": {**BASE["metrics"], "repo.over_cap_files": float("nan")}}, "NaN"),
        ({"ignore_lists": {"knip_ignores": float("inf")}}, "Infinity"),
        ({"split_file_coupling": {"runs": float("nan")}}, "NaN"),
    ],
)
def test_a_value_no_comparison_can_order_is_refused_even_with_the_label(repo, change, constant):
    with on_main(repo):
        write_baseline(repo, **BASE)
    write_baseline(repo, **{**BASE, **change})
    commit(repo, "unorderable")

    refused = guard(repo, ["ratchet-loosen"])
    assert refused.returncode == 1
    assert f"{constant} is not a number the ratchet can compare" in refused.stderr
