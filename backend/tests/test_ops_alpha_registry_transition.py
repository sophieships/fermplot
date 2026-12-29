"""Test alpha deploys across the change in registry packages."""

from __future__ import annotations

import shutil

import pytest

from tests.ops_host_fixtures import Releases, calls, commit_release, image_tag
from tests.ops_host_fixtures import releases as releases

pytestmark = pytest.mark.tooling


@pytest.mark.parametrize("cached", [True, False], ids=["cached", "pruned"])
def test_going_back_uses_the_private_digest_from_the_deploy_log(releases: Releases, cached: bool):
    legacy_repo = "ghcr.io/sophieships/fermplot-backend"
    legacy_tag = commit_release(releases.repo, "legacy", legacy_repo)
    state = releases.host / "state"
    box = releases.host / "deploy"
    env_file = box / ".env.prod"
    env_file.write_text(env_file.read_text().replace(releases.live, legacy_tag))
    (state / "running-image").write_text(f"{legacy_repo}:{legacy_tag}\n")
    shutil.copy(releases.repo / "docker-compose.prod.yml", box)
    forward_tag = commit_release(releases.repo, "public")
    (state / "unpublished").write_text(f"{legacy_repo}:{forward_tag}\n")
    recorded = f"{legacy_repo}@sha256:{'b' * 64}"
    (state / f"digest-{legacy_tag}").write_text(f"sha256:{'b' * 64}\n")
    forward = releases.deploy(forward_tag)
    assert forward.returncode == 0, forward.stdout + forward.stderr
    assert f"from_images={recorded}" in releases.log()[-1]

    (releases.host / "log" / "alpha-deploys.log").write_text(
        f"2026-11-16T12:00:00Z from=sha-older from_images={legacy_repo}@sha256:{'a' * 64} "
        f"to={legacy_tag} to_images={recorded} kind=code-only smoke=pass rolled_back=no\n"
    )
    (state / "running-image").write_text(f"ghcr.io/sophieships/fermplot/backend:{forward_tag}\n")
    (state / "calls").write_text("")
    (state / f"digest-{legacy_tag}").write_text(f"sha256:{'c' * 64}\n")
    if not cached:
        (state / "pruned").write_text(f"{recorded}\n")

    back = releases.deploy(legacy_tag)

    if cached:
        assert back.returncode == 0, back.stdout + back.stderr
        pin = f"tag {recorded} {legacy_repo}:{legacy_tag}"
        assert calls(releases.host).index(pin) < calls(releases.host).index(
            "up -d --wait --remove-orphans"
        )
        assert not any(call.startswith("pull") for call in calls(releases.host))
        assert image_tag(releases.host) == legacy_tag
    else:
        assert back.returncode == 1
        assert "authentication required" in back.stderr
        assert calls(releases.host) == [f"pull {recorded}"]
        assert image_tag(releases.host) == forward_tag
