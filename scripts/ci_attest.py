#!/usr/bin/env python3
"""Attest a green local ``make ci`` as the pull request's ``CI success`` status.

A fallback for a hosted run that never starts, never a way past one that is slow or red:
it refuses unless the tree is clean, HEAD is the pushed pull-request head and no hosted job
for that commit has started. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ci_evidence import _get, _token  # noqa: E402

CONTEXT = "CI success"
WORKFLOW = "ci.yml"


class Refused(Exception):
    """This commit may not be attested."""


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def _api(path: str) -> dict | list:
    return json.loads(_get(path))


def _post(path: str, payload: dict) -> None:
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    request = urllib.request.Request(
        f"{api}{path}",
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {_token()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=30):
        pass


def require_attestable(repo: str) -> str:
    """Return HEAD when it may be attested, or raise ``Refused`` saying why not."""
    if _git("status", "--porcelain", "--untracked-files=normal"):
        raise Refused("the tree is dirty; the attested commit must be exactly what ran")
    head = _git("rev-parse", "HEAD")
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    owner = repo.split("/")[0]
    pulls = _api(f"/repos/{repo}/pulls?state=open&head={owner}:{branch}")
    if len(pulls) != 1:
        raise Refused(f"expected one open pull request for {branch}, found {len(pulls)}")
    if pulls[0]["head"]["sha"] != head:
        raise Refused(f"HEAD {head[:12]} is not the pushed pull-request head; push first")
    if pulls[0]["draft"]:
        raise Refused("the pull request is a draft, so no hosted run is expected; mark it ready")
    runs = _api(f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?head_sha={head}")
    for run in runs["workflow_runs"]:
        jobs = _api(f"/repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")["jobs"]
        if any(job["status"] != "queued" and job["conclusion"] != "skipped" for job in jobs):
            raise Refused(
                f"the hosted run started ({run['html_url']}); "
                "a slow or red hosted run is never attested over"
            )
    return head


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--gate-command", default="make ci")
    args = parser.parse_args(argv)
    try:
        head = require_attestable(args.repo)
        gate = subprocess.run(shlex.split(args.gate_command)).returncode
        if gate != 0:
            print(f"ci-attest: the gate failed (exit {gate}); nothing attested.", file=sys.stderr)
            return gate
        if require_attestable(args.repo) != head:
            raise Refused("HEAD moved while the gate ran")
    except Refused as refused:
        print(f"ci-attest: refusing, {refused}.", file=sys.stderr)
        return 1
    _post(
        f"/repos/{args.repo}/statuses/{head}",
        {
            "state": "success",
            "context": CONTEXT,
            "description": f"make ci passed on {platform.node()}; the hosted run never started",
        },
    )
    print(f"ci-attest: posted {CONTEXT} on {head[:12]} from {platform.node()}.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
