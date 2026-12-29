"""Require immutable Git references for GitHub Actions."""

import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.tooling

GITHUB = Path(__file__).resolve().parents[2] / ".github"


def test_external_github_actions_use_full_commit_shas() -> None:
    """Reject mutable remote action and reusable workflow references."""
    paths = [
        *GITHUB.glob("workflows/*.yml"),
        *GITHUB.glob("workflows/*.yaml"),
        *GITHUB.glob("actions/**/action.yml"),
        *GITHUB.glob("actions/**/action.yaml"),
    ]
    unpinned = []
    for path in sorted(paths):
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        jobs = config["jobs"].values() if path.parent == GITHUB / "workflows" else (config["runs"],)
        for job in jobs:
            for step in (job, *job.get("steps", ())):
                uses = step.get("uses")
                if uses is None or uses.startswith(("./", "docker://")):
                    continue
                if not re.fullmatch(r"[0-9a-fA-F]{40}", uses.partition("@")[2]):
                    unpinned.append(f"{path.relative_to(GITHUB.parent)}: {uses}")

    assert unpinned == [], "Expected full commit SHAs for:\n" + "\n".join(unpinned)
