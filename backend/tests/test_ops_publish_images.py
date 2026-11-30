"""Tests for `make publish-images` against stub git, gh and a docker whose registry is a directory."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BACKEND = "ghcr.io/sophieships/fermplot-backend"
FRONTEND = "ghcr.io/sophieships/fermplot-frontend"
TAG = "sha-abc1234"

STUBS = {
    "git": """case "$*" in
    "rev-parse --short HEAD") echo abc1234 ;;
    "status --porcelain --untracked-files=normal") cat "$STUB_STATE/dirty" 2> /dev/null || true ;;
    "rev-parse --abbrev-ref HEAD") echo main ;;
    "fetch --quiet origin main") ;;
    "rev-parse HEAD" | "rev-parse FETCH_HEAD") echo abc1234abc1234abc1234abc1234abc1234abc1 ;;
    *) echo "stub git: unexpected $*" >&2; exit 1 ;;
esac
""",
    "gh": "echo 1\n",
    "docker": r"""set -euo pipefail
registry="$STUB_STATE/registry"
key() { tr / _ <<< "$1"; }
[ "$1" = buildx ] || { echo "stub docker: unexpected $*" >&2; exit 1; }
shift
case "$1" in
    inspect) echo "Driver: docker-container" ;;
    create) ;;
    imagetools)
        if [ "$2" = create ]; then
            echo "latest $5" >> "$STUB_STATE/calls"
            cp "$registry/$(key "$5")" "$registry/$(key "$4")"
            exit 0
        fi
        reference="${!#}"
        if [ -e "$STUB_STATE/registry-down" ]; then
            echo "ERROR: failed to do request: Head \"https://ghcr.io/v2/\": dial tcp: i/o timeout" >&2
            exit 1
        fi
        if [ ! -e "$registry/$(key "$reference")" ]; then
            echo "ERROR: $reference: not found" >&2
            exit 1
        fi
        cat "$registry/$(key "$reference")" ;;
    build)
        while [ "$1" != --tag ]; do shift; done
        echo "build $2" >> "$STUB_STATE/calls"
        count=$(($(cat "$STUB_STATE/builds") + 1))
        echo "$count" > "$STUB_STATE/builds"
        printf 'sha256:%064d\n' "$count" > "$registry/$(key "$2")" ;;
esac
""",
}


@pytest.fixture
def box(tmp_path: Path) -> Path:
    """A Mac whose git is on a green main commit, logged in to an empty registry."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        stub = bin_dir / name
        stub.write_text(f"#!/usr/bin/env bash\n{body}")
        stub.chmod(0o755)
    state = tmp_path / "state"
    (state / "registry").mkdir(parents=True)
    (state / "calls").write_text("")
    (state / "builds").write_text("0\n")
    (tmp_path / "docker-config").mkdir()
    (tmp_path / "docker-config" / "config.json").write_text('{"auths": {"ghcr.io": {}}}\n')
    (tmp_path / ".env.publish").write_text(
        "NEXT_PUBLIC_API_URL=\nNEXT_PUBLIC_AUTH_MODE=jwt\nNEXT_PUBLIC_DOCS_URL=\n"
    )
    return tmp_path


def _publish(box: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "make",
            "--no-print-directory",
            "-C",
            str(REPO),
            "publish-images",
            f"PUBLISH_ENV_FILE={os.path.relpath(box / '.env.publish', REPO)}",
            *args,
        ],
        env={
            **os.environ,
            "PATH": f"{box / 'bin'}:{os.environ['PATH']}",
            "DOCKER_CONFIG": str(box / "docker-config"),
            "STUB_STATE": str(box / "state"),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def _registry(box: Path, reference: str) -> str:
    return (box / "state" / "registry" / reference.replace("/", "_")).read_text().strip()


def _calls(box: Path) -> list[str]:
    return (box / "state" / "calls").read_text().splitlines()


def _digest(build: int) -> str:
    return f"sha256:{build:064d}"


def test_a_publish_pushes_each_image_and_prints_its_digest(box: Path):
    completed = _publish(box)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _calls(box) == [
        f"build {BACKEND}:{TAG}",
        f"build {FRONTEND}:{TAG}",
        f"latest {BACKEND}:{TAG}",
        f"latest {FRONTEND}:{TAG}",
    ]
    assert f"{BACKEND}@{_digest(1)}" in completed.stdout
    assert f"{FRONTEND}@{_digest(2)}" in completed.stdout
    assert _registry(box, f"{FRONTEND}:latest") == _digest(2)


def test_a_second_publish_of_the_same_commit_keeps_the_published_images(box: Path):
    assert _publish(box).returncode == 0
    (box / "state" / "calls").write_text("")

    completed = _publish(box)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert not [call for call in _calls(box) if call.startswith("build")]
    assert _registry(box, f"{BACKEND}:{TAG}") == _digest(1)
    assert _registry(box, f"{FRONTEND}:{TAG}") == _digest(2)
    assert f"{BACKEND}@{_digest(1)}" in completed.stdout
    assert f"{FRONTEND}@{_digest(2)}" in completed.stdout


def test_a_rerun_after_a_stalled_publish_builds_only_the_missing_image(box: Path):
    (box / "state" / "registry" / f"{BACKEND}:{TAG}".replace("/", "_")).write_text(
        f"{_digest(7)}\n"
    )

    completed = _publish(box)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _calls(box) == [
        f"build {FRONTEND}:{TAG}",
        f"latest {BACKEND}:{TAG}",
        f"latest {FRONTEND}:{TAG}",
    ]
    assert _registry(box, f"{BACKEND}:{TAG}") == _digest(7)
    assert _registry(box, f"{BACKEND}:latest") == _digest(7)


def test_a_registry_that_does_not_answer_is_refused_before_anything_is_built(box: Path):
    (box / "state" / "registry-down").write_text("")

    completed = _publish(box)

    assert completed.returncode != 0
    assert f"cannot read {BACKEND}:{TAG} from the registry" in completed.stderr
    assert _calls(box) == []


def test_a_dirty_tree_whose_tag_is_published_is_refused(box: Path):
    (box / "state" / "dirty").write_text(" M backend/app/main.py\n")
    (box / "state" / "registry" / f"{BACKEND}:{TAG}-dirty".replace("/", "_")).write_text(
        f"{_digest(7)}\n"
    )

    completed = _publish(box, "FORCE=1")

    assert completed.returncode != 0
    assert f"{BACKEND}:{TAG}-dirty is already published" in completed.stderr
    assert _calls(box) == []
    assert _registry(box, f"{BACKEND}:{TAG}-dirty") == _digest(7)
