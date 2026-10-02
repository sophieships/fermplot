#!/usr/bin/env python3
"""Check fresh CI and main evidence before a local merge decision; never merge or publish."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ci_attest import CONTEXT  # noqa: E402
from ci_evidence import UNVERIFIABLE, WORKFLOW_PATH, _get  # noqa: E402
from ci_main import FIX_LABEL, WORKFLOW, main_runs  # noqa: E402


class Refused(Exception):
    """The available evidence does not admit this pull request."""


def _api(path: str):
    return json.loads(_get(path))


def _listing(path: str, key: str | None = None) -> list[dict]:
    items = []
    total = None
    for page in range(1, 11):
        separator = "&" if "?" in path else "?"
        body = _api(f"{path}{separator}per_page=100&page={page}")
        batch = body[key] if key else body
        if not isinstance(batch, list):
            raise Refused("malformed API listing")
        items.extend(batch)
        if key:
            if total is not None and total != body["total_count"]:
                raise Refused("CI evidence changed during pagination; retry")
            total = body["total_count"]
            if len(items) == total:
                return items
            if len(items) > total or len(batch) != 100:
                raise Refused("incomplete CI evidence listing")
        elif len(batch) < 100:
            return items
    raise Refused("CI evidence exceeds the 1000-item lookup bound")


def _pull(repo: str, number: int, head: str) -> dict:
    pull = _api(f"/repos/{repo}/pulls/{number}")
    if pull["state"] != "open" or pull["merged"] or pull["draft"] is not False:
        raise Refused("the pull request must be open, unmerged and ready for review")
    if pull["head"]["sha"] != head:
        raise Refused(f"expected head {head}, current pull-request head is {pull['head']['sha']}")
    if pull["base"]["ref"] != "main" or pull["base"]["repo"]["full_name"] != repo:
        raise Refused("the pull request must target this repository's main branch")
    return pull


def _jobs(repo: str, run: dict, head: str) -> list[dict]:
    jobs = _listing(f"/repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest", "jobs")
    if any(job["run_id"] != run["id"] or job["head_sha"] != head for job in jobs):
        raise Refused("hosted job evidence does not belong to the current head and run")
    return jobs


def _run_order(run: dict) -> tuple[datetime, int]:
    started = run["run_started_at"]
    if started is None:
        if run["status"] == "completed":
            raise Refused("completed hosted CI has no execution timestamp")
        started = run["created_at"]
    instant = datetime.fromisoformat(started.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        raise Refused("hosted CI execution timestamp has no timezone")
    return instant, run["id"]


def _require_ci(repo: str, number: int, pull: dict) -> str:
    head = pull["head"]["sha"]
    runs = _listing(
        f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?head_sha={head}", "workflow_runs"
    )
    for run in runs:
        if (
            run["head_sha"] != head or run["path"] != WORKFLOW_PATH
            or run["head_repository"]["full_name"] != pull["head"]["repo"]["full_name"]
            or run["event"] not in {"pull_request", "workflow_dispatch"}
        ):
            raise Refused("hosted CI evidence does not identify this pull-request head")
        if run["event"] == "pull_request" and not any(
            item["number"] == number and item["head"]["sha"] == head
            for item in run["pull_requests"]
        ):
            raise Refused("hosted CI run is not associated with this pull request")
    statuses = _listing(f"/repos/{repo}/commits/{head}/statuses")
    attestations = [status for status in statuses if status["context"] == CONTEXT]
    if attestations and max(attestations, key=lambda item: item["id"])["state"] != "success":
        raise Refused(f"the current-head {CONTEXT} commit status is not successful")
    if runs:
        run = max(runs, key=_run_order)
        jobs = _jobs(repo, run, head)
        gates = [job for job in jobs if job["name"] == CONTEXT]
        if run["status"] == "completed" and run["conclusion"] == "success":
            if any(candidate["status"] != "completed" for candidate in runs):
                raise Refused("a current-head hosted run is still active; wait for its verdict")
            if len(gates) != 1 or any(
                job["status"] != "completed" or job["conclusion"] != "success"
                for job in gates
            ):
                raise Refused(f"the latest hosted run has no successful {CONTEXT} job")
            current = _api(f"/repos/{repo}/actions/runs/{run['id']}")
            if any(current[key] != run[key] for key in (
                "id", "head_sha", "status", "conclusion", "run_attempt"
            )):
                raise Refused("hosted CI changed during admission; retry")
            return run["html_url"]
        # An attestation is only compatible with a hosted run that never started.
        for candidate in runs:
            if candidate["status"] not in {"queued", "waiting", "pending", "requested"}:
                raise Refused(f"hosted CI is not successful: {candidate['html_url']}")
            candidate_jobs = jobs if candidate is run else _jobs(repo, candidate, head)
            if any(job["status"] != "queued" and job["conclusion"] != "skipped"
                   for job in candidate_jobs):
                raise Refused("hosted CI started; a commit status cannot override it")
    if not attestations:
        raise Refused(f"no successful current-head {CONTEXT} evidence")
    return "local attestation"


def admit(args: argparse.Namespace) -> int:
    """Print admission only for a ready, unchanged head with CI and fresh main evidence."""
    try:
        pull = _pull(args.repo, args.pr, args.head)
        evidence = _require_ci(args.repo, args.pr, pull)
        runs = main_runs(args.repo, latest=True, read=_api)
        if not runs:
            raise Refused("main's latest decided full-validation verdict is unknown")
        main = runs[0]
        if (main["status"] != "completed" or main["event"] != "push"
                or main["head_branch"] != "main" or main["path"] != WORKFLOW_PATH):
            raise Refused("main evidence is not a completed main-push CI run")
        red = main["conclusion"] != "success"
        fix = FIX_LABEL in {label["name"] for label in pull["labels"]}
        if red and not fix:
            raise Refused(f"main is red: {main['html_url']}; repair main before routine merges")
        current = _pull(args.repo, args.pr, args.head)
        if (current["base"]["sha"] != pull["base"]["sha"]
                or (FIX_LABEL in {label["name"] for label in current["labels"]}) != fix):
            raise Refused("pull-request base or fix-main label changed during admission; retry")
    except (Refused, *UNVERIFIABLE, subprocess.CalledProcessError, TypeError) as error:
        print(f"ci-admit: refusing admission: {error}", file=sys.stderr)
        return 1
    print(f"admission=true\nhead={args.head}\nmain={'red (fix-main)' if red else 'green'}"
          f"\nmain_url={main['html_url']}\nci={evidence}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the read-only admission command for an explicitly expected pull-request head."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--head", required=True)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo) or args.pr < 1:
        parser.error("--repo must be OWNER/REPO and --pr must be positive")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", args.head):
        parser.error("--head must be a full 40-character commit SHA")
    args.head = args.head.lower()
    return admit(args)


if __name__ == "__main__":
    raise SystemExit(main())
