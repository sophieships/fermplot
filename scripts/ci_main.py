"""Read main's recent decided CI runs from the GitHub API. Standard library only."""

from __future__ import annotations

import json
import os
import urllib.request

WORKFLOW = "ci.yml"
DECIDED = ("success", "failure", "timed_out")


def _api(path: str) -> dict:
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    request = urllib.request.Request(
        f"{api}{path}",
        headers={
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
    return json.loads(body) if body else {}


def main_runs(repo: str) -> list[dict]:
    """Return main's recent decided runs, newest first."""
    listing = _api(f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs"
                   "?branch=main&event=push&status=completed&per_page=30")
    # A run coalesced away is cancelled and says nothing about main.
    return [run for run in listing["workflow_runs"] if run["conclusion"] in DECIDED]
