"""The publish workflow moves :latest only while its commit is main's head."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.tooling

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/publish-images.yml"
SHA = "a" * 40
NEWER_SHA = "b" * 40
STUBS = {
    "gh": """#!/usr/bin/env bash
[ "$*" = "api repos/owner/repo/commits/main --jq .sha" ] || exit 64
[ -n "$MAIN_HEAD" ] || exit 1
echo "$MAIN_HEAD"
""",
    "docker": """#!/usr/bin/env bash
echo "$*" >> "$DOCKER_CALLS"
""",
}


def _move_latest(
    tmp_path: Path, main_head: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["publish"]["steps"]
    script = next(step["run"] for step in steps if step.get("name") == "Move latest")
    for name, body in STUBS.items():
        stub = tmp_path / name
        stub.write_text(body, encoding="utf-8")
        stub.chmod(0o755)
    calls = tmp_path / "docker-calls"
    calls.touch()
    result = subprocess.run(
        ["bash", "-c", script],
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "GITHUB_REPOSITORY": "owner/repo",
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
            "IMAGES": "registry/images",
            "TAG": "sha-aaaaaaaaa",
            "SHA": SHA,
            "MAIN_HEAD": main_head,
            "DOCKER_CALLS": str(calls),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, calls.read_text(encoding="utf-8").splitlines()


def test_main_head_moves_both_latest_tags(tmp_path: Path) -> None:
    result, docker_calls = _move_latest(tmp_path, SHA)

    assert result.returncode == 0, result.stderr
    assert docker_calls == [
        f"buildx imagetools create --tag registry/images/{image}:latest registry/images/{image}:sha-aaaaaaaaa"
        for image in ("backend", "frontend")
    ]


def test_commit_behind_main_leaves_latest_in_place(tmp_path: Path) -> None:
    result, docker_calls = _move_latest(tmp_path, NEWER_SHA)

    assert result.returncode == 0, result.stderr
    assert docker_calls == []
    assert "not main's head" in result.stdout


def test_unreadable_main_head_refuses_to_move_latest(tmp_path: Path) -> None:
    result, docker_calls = _move_latest(tmp_path, "")

    assert result.returncode == 1
    assert docker_calls == []
