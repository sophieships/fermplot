"""Tests for scripts/ops/stale-images.sh against a stub box."""

from pathlib import Path

import pytest

from tests.ops_host_fixtures import OPS, add_image, calls, run_script, stub_host

pytestmark = pytest.mark.tooling

BACKEND = "ghcr.io/sophieships/fermplot/backend"
FRONTEND = "ghcr.io/sophieships/fermplot/frontend"


@pytest.fixture
def host(tmp_path: Path) -> Path:
    return stub_host(tmp_path)


def test_stale_images_on_alpha_keeps_the_two_newest_releases(host: Path):
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-ab05a2117\n")
    dates = {
        "sha-165a1e96a": "2026-12-07 22:15:00",
        "sha-2a2d39e54": "2026-12-05 01:15:00",
        "sha-3a5a40f69": "2026-12-05 04:15:00",
        "sha-503199a41": "2026-12-05 07:15:00",
        "sha-ab05a2117": "2026-12-08 01:15:00",
        "sha-ee9f3ccf3": "2026-12-07 07:15:00",
        "sha-f2a649ffd": "2026-12-05 10:15:00",
    }
    containers = []
    for repo in (BACKEND, FRONTEND):
        for tag, created_at in dates.items():
            ref = f"{repo}:{tag}"
            image_id = add_image(host, ref, created_at)
            if tag == "sha-ab05a2117":
                containers.append(f"{ref} {image_id}")
    for ref in ("nginx:alpine", "postgres:16-alpine"):
        containers.append(f"{ref} {add_image(host, ref, '2026-12-01 00:00:00')}")
    add_image(host, "registry.k8s.io/pause:<none>", "2026-12-01 00:00:00")
    (host / "state" / "containers").write_text("\n".join(containers) + "\n")

    completed = run_script(host, OPS / "stale-images.sh")

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == [
        f"{repo}:{tag}"
        for repo in (BACKEND, FRONTEND)
        for tag in (
            "sha-2a2d39e54",
            "sha-3a5a40f69",
            "sha-503199a41",
            "sha-ee9f3ccf3",
            "sha-f2a649ffd",
        )
    ]
    assert calls(host) == []


def test_stale_images_keeps_container_and_slot_references(host: Path):
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-live\n")
    (host / "deploy" / ".env.next").write_text("IMAGE_TAG=sha-next\n")
    prev = host / "data" / "prev" / "20261208T000000Z"
    prev.mkdir(parents=True)
    (prev / "image-tag").write_text("sha-prev\n")
    digest = "sha256:" + "1" * 64
    (prev / "image-digests").write_text(f"{FRONTEND}@sha256:{'2' * 64},{BACKEND}@{digest}\n")
    stopped = add_image(host, f"{BACKEND}:sha-stopped", "2026-12-01 00:00:00")
    (host / "state" / "containers").write_text(f"{BACKEND}:sha-stopped {stopped}\n")
    add_image(host, f"{BACKEND}:sha-digest-only", "2026-12-01 00:00:00", digest=digest)
    add_image(host, f"{FRONTEND}:sha-prev", "2026-12-01 00:00:00")
    add_image(host, f"{FRONTEND}:sha-live", "2026-12-01 00:00:00")
    add_image(host, f"{BACKEND}:sha-next", "2026-12-01 00:00:00")
    add_image(host, f"{BACKEND}:sha-newest", "2026-12-08 00:00:00")
    add_image(host, f"{BACKEND}:sha-second", "2026-12-07 00:00:00")
    add_image(host, f"{FRONTEND}:sha-second", "2026-12-01 00:00:00")
    add_image(host, "ghcr.io/sophieships/fermplot-backend:sha-retired", "2026-12-03 00:00:00")
    add_image(host, "ghcr.io/sophieships/fermplot-frontend:sha-retired", "2026-12-03 00:00:00")
    add_image(host, "ghcr.io/another-owner/fermplot/backend:sha-retired", "2026-12-03 00:00:00")

    completed = run_script(host, OPS / "stale-images.sh")

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == [
        "ghcr.io/sophieships/fermplot-backend:sha-retired",
        "ghcr.io/sophieships/fermplot-frontend:sha-retired",
    ]
