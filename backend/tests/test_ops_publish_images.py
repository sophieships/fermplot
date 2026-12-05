"""Test publishing from a Git repository against a stub CI service and registry."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BACKEND = "ghcr.io/sophieships/fermplot/backend"
FRONTEND = "ghcr.io/sophieships/fermplot/frontend"
STUBS = {
    "gh": """if [ -f "$STUB_STATE/ci-red" ]; then echo 0; else echo 1; fi
""",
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
        count=$(($(cat "$STUB_STATE/builds") + 1))
        printf '%s\n' "$@" > "$STUB_STATE/build-$count"
        while [ "$1" != --tag ]; do shift; done
        reference="$2"
        echo "build $reference" >> "$STUB_STATE/calls"
        echo "$count" > "$STUB_STATE/builds"
        shift 2
        while [ "$#" -gt 1 ]; do
            case "$1" in
                --file) cp "$2" "$STUB_STATE/Dockerfile-$count"; shift ;;
                --build-context) cp -R "${2#*=}" "$STUB_STATE/${2%%=*}"; shift ;;
            esac
            shift
        done
        cp -R "$1" "$STUB_STATE/context-$count"
        printf 'sha256:%064d\n' "$count" > "$registry/$(key "$reference")" ;;
esac
""",
}


@pytest.fixture
def box(tmp_path: Path) -> Path:
    """Set up a green main commit and an empty registry."""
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
    repo = tmp_path / "repo"
    for name, content in {
        ".gitignore": "__pycache__/\n",
        "backend/app/main.py": "version = 1\n",
        "frontend/package.json": '{"version": "1.0.0"}\n',
        "docker/backend/Dockerfile": "FROM scratch\n",
        "docker/frontend/Dockerfile": "FROM scratch\n",
        "docker/frontend/nginx.conf": "events {}\n",
        "docs/contracts/fixtures/golden/openapi.json": "{}\n",
    }.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (repo / "scripts/ops").mkdir(parents=True)
    shutil.copy(REPO / "scripts/ops/publish-images.sh", repo / "scripts/ops")
    shutil.copy(REPO / "make/publish.mk", repo / "Makefile")
    for args in (
        ["init", "--initial-branch=main"],
        ["add", "."],
        [
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            "commit",
            "-m",
            "Initial commit",
        ],
        ["remote", "add", "origin", "."],
    ):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    return tmp_path


@pytest.fixture
def tag(box: Path) -> str:
    """Return the release tag for the fixture commit."""
    short_sha = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=box / "repo", text=True
    ).strip()
    return f"sha-{short_sha}"


def _publish(box: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "make",
            "--no-print-directory",
            "-C",
            str(box / "repo"),
            "publish-images",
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


def test_a_publish_pushes_each_image_and_prints_its_digest(box: Path, tag: str):
    completed = _publish(box)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _calls(box) == [
        f"build {BACKEND}:{tag}",
        f"build {FRONTEND}:{tag}",
        f"latest {BACKEND}:{tag}",
        f"latest {FRONTEND}:{tag}",
    ]
    assert f"{BACKEND}@{_digest(1)}" in completed.stdout
    assert f"{FRONTEND}@{_digest(2)}" in completed.stdout
    assert _registry(box, f"{FRONTEND}:latest") == _digest(2)


def test_a_second_publish_of_the_same_commit_keeps_the_published_images(box: Path, tag: str):
    assert _publish(box).returncode == 0
    (box / "state" / "calls").write_text("")

    completed = _publish(box)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert not [call for call in _calls(box) if call.startswith("build")]
    assert _registry(box, f"{BACKEND}:{tag}") == _digest(1)
    assert _registry(box, f"{FRONTEND}:{tag}") == _digest(2)
    assert f"{BACKEND}@{_digest(1)}" in completed.stdout
    assert f"{FRONTEND}@{_digest(2)}" in completed.stdout


def test_buildx_pushes_release_tags_and_exports_cache_to_separate_packages(box: Path, tag: str):
    completed = _publish(box)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    for number, image, cache in (
        (1, BACKEND, "ghcr.io/sophieships/fermplot-backend:buildcache"),
        (2, FRONTEND, "ghcr.io/sophieships/fermplot-frontend:buildcache"),
    ):
        args = (box / "state" / f"build-{number}").read_text().splitlines()
        assert args[args.index("--tag") + 1] == f"{image}:{tag}"
        assert args[args.index("--cache-from") + 1] == f"type=registry,ref={cache}"
        assert args[args.index("--cache-to") + 1] == f"type=registry,ref={cache},mode=max"


def test_a_rerun_after_a_stalled_publish_builds_only_the_missing_image(box: Path, tag: str):
    (box / "state" / "registry" / f"{BACKEND}:{tag}".replace("/", "_")).write_text(
        f"{_digest(7)}\n"
    )

    completed = _publish(box)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _calls(box) == [
        f"build {FRONTEND}:{tag}",
        f"latest {BACKEND}:{tag}",
        f"latest {FRONTEND}:{tag}",
    ]
    assert _registry(box, f"{BACKEND}:{tag}") == _digest(7)
    assert _registry(box, f"{BACKEND}:latest") == _digest(7)


def test_a_registry_that_does_not_answer_is_refused_before_anything_is_built(box: Path, tag: str):
    (box / "state" / "registry-down").write_text("")

    completed = _publish(box)

    assert completed.returncode != 0
    assert f"cannot read {BACKEND}:{tag} from the registry" in completed.stderr
    assert _calls(box) == []


def test_a_forced_publish_from_a_dirty_tree_keeps_existing_release_tags(box: Path, tag: str):
    (box / "repo" / "backend" / "app" / "main.py").write_text("version = 2\n")
    (box / "state" / "registry" / f"{BACKEND}:{tag}".replace("/", "_")).write_text(
        f"{_digest(7)}\n"
    )

    completed = _publish(box, "FORCE=1")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _calls(box) == [f"build {FRONTEND}:{tag}"]
    assert _registry(box, f"{BACKEND}:{tag}") == _digest(7)


def test_a_dirty_tree_builds_only_from_the_commit(box: Path, tag: str):
    repo = box / "repo"
    app = repo / "backend" / "app"
    (app / "main.py").write_text("version = 2\n")
    subprocess.run(["git", "add", "backend/app/main.py"], cwd=repo, check=True)
    (app / "local.txt").write_text("untracked\n")
    (app / "__pycache__").mkdir()
    (app / "__pycache__" / "main.pyc").write_bytes(b"ignored")
    (repo / "frontend" / "package.json").write_text('{"version": "2.0.0"}\n')
    (repo / "docker" / "backend" / "Dockerfile").write_text("FROM alpine\n")
    (repo / "docker" / "frontend" / "Dockerfile").write_text("FROM alpine\n")
    (repo / "docker" / "frontend" / "nginx.conf").write_text("uncommitted\n")
    (repo / "docs" / "contracts" / "fixtures" / "golden" / "openapi.json").write_text(
        '{"uncommitted": true}\n'
    )

    completed = _publish(box, "FORCE=1")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _calls(box) == [f"build {BACKEND}:{tag}", f"build {FRONTEND}:{tag}"]
    state = box / "state"
    exported_app = state / "context-1" / "app"
    assert (exported_app / "main.py").read_text() == "version = 1\n"
    assert not (exported_app / "local.txt").exists()
    assert not (exported_app / "__pycache__" / "main.pyc").exists()
    assert (state / "context-2" / "package.json").read_text() == '{"version": "1.0.0"}\n'
    assert (state / "Dockerfile-1").read_text() == "FROM scratch\n"
    assert (state / "Dockerfile-2").read_text() == "FROM scratch\n"
    assert (state / "nginx-config" / "nginx.conf").read_text() == "events {}\n"
    assert (state / "golden" / "openapi.json").read_text() == "{}\n"


def test_a_forced_publish_from_a_dirty_tree_requires_green_ci(box: Path):
    (box / "repo" / "backend" / "app" / "main.py").write_text("version = 2\n")
    (box / "state" / "ci-red").touch()

    completed = _publish(box, "FORCE=1")

    assert completed.returncode != 0
    assert "has no green CI run on main and no merge train status" in completed.stderr
    assert _calls(box) == []
