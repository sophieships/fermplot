#!/usr/bin/env python3
"""Keep main's full validation honest: block merges while it is red and find the culprit.

``state`` tells a pull-request gate whether main is red and whether this pull request is
the labelled fix. ``culprit`` reruns a red run's failing tests at each commit merged since
the last green run, and ``revert`` opens the revert pull request. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

WORKFLOW = "ci.yml"
FIX_LABEL = "fix-main"
DECIDED = ("success", "failure", "timed_out")


def _api(path: str, payload: dict | None = None) -> dict:
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    request = urllib.request.Request(
        f"{api}{path}",
        data=None if payload is None else json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
    return json.loads(body) if body else {}


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def main_runs(repo: str) -> list[dict]:
    """Return main's completed full runs that reached a verdict, newest first."""
    listing = _api(
        f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs"
        "?branch=main&event=push&status=completed&per_page=30"
    )
    # A run coalesced away is cancelled and says nothing about main.
    return [run for run in listing["workflow_runs"] if run["conclusion"] in DECIDED]


def state(args: argparse.Namespace) -> int:
    """Print whether main is red and whether this pull request may merge anyway."""
    outputs = {"main": "green", "blocked": "false"}
    try:
        runs = main_runs(args.repo)
        if runs and runs[0]["conclusion"] != "success":
            outputs["main"] = "red"
            outputs["main_url"] = runs[0]["html_url"]
            labels = _api(f"/repos/{args.repo}/issues/{args.pr}/labels") if args.pr else []
            if FIX_LABEL not in {label["name"] for label in labels}:
                outputs["blocked"] = "true"
    except (urllib.error.URLError, OSError) as error:
        # Main validates every merge itself, so an unreadable state does not block this one.
        outputs["main"] = "unknown"
        print(f"ci_main: could not read main's state: {error!r}", file=sys.stderr)
    print("\n".join(f"{key}={value}" for key, value in outputs.items()))
    return 0


def failing_tests(phase_files: list[Path]) -> dict[str, list[str]]:
    """Map each timing lane to the test IDs that failed in it."""
    failed: dict[str, list[str]] = {}
    for path in phase_files:
        lane = path.name.removesuffix("-phases.ndjson")
        ids = {
            row["nodeid"]
            for row in map(json.loads, path.read_text().splitlines())
            if row.get("outcome") == "failed" and "nodeid" in row
        }
        if ids:
            failed[lane] = sorted(ids)
    return failed


class CannotRerun(Exception):
    """A merged commit could not run the failing tests at all."""


def first_failing_commit(
    good: str, bad: str, command: list[str], *, prepare: list[str], subdir: str
) -> str | None:
    """Return the first commit merged after ``good`` at which ``command`` fails its tests."""
    commits = _git("rev-list", "--first-parent", "--reverse", f"{good}..{bad}").split()
    for commit in commits:
        with tempfile.TemporaryDirectory(prefix="ci-culprit-") as scratch:
            tree = Path(scratch) / "tree"
            _git("worktree", "add", "--detach", str(tree), commit)
            try:
                print(f"ci_main: rerunning at {commit[:12]}", file=sys.stderr, flush=True)
                if prepare:
                    subprocess.run(prepare, cwd=tree / subdir, check=True, stdout=sys.stderr)
                code = subprocess.run(command, cwd=tree / subdir, stdout=sys.stderr).returncode
            finally:
                _git("worktree", "remove", "--force", str(tree))
        # pytest exits 1 for failed tests; any other failure proves nothing about the commit.
        if code == 1:
            return commit
        if code != 0:
            raise CannotRerun(f"{commit[:12]} exited {code}")
    return None


def culprit(args: argparse.Namespace) -> int:
    """Print the culprit of this red run, or nothing when the failure does not reproduce."""
    runs = main_runs(args.repo)
    good = next((run["head_sha"] for run in runs if run["conclusion"] == "success"), None)
    failed = failing_tests([Path(path) for path in args.phases])
    if good is None or not failed:
        print("ci_main: no green main run or no failing test ID to rerun.", file=sys.stderr)
        return 0
    for lane, ids in failed.items():
        base = args.integration_command if lane == "ci-integration" else args.unit_command
        try:
            commit = first_failing_commit(
                good,
                args.bad,
                [*shlex.split(base), *ids],
                prepare=shlex.split(args.prepare_command),
                subdir=args.subdir,
            )
        except (CannotRerun, subprocess.CalledProcessError) as error:
            print(f"ci_main: cannot isolate {lane}: {error}", file=sys.stderr)
            continue
        if commit is not None:
            print(f"culprit={commit}\nlane={lane}")
            return 0
    print("ci_main: no merged commit reproduces the failure; not reverting.", file=sys.stderr)
    return 0


def revert(args: argparse.Namespace) -> int:
    """Push a revert of the culprit and open its pull request labelled as the fix."""
    branch = f"revert/{args.culprit[:12]}"
    parents = _git("rev-list", "--parents", "-n", "1", args.culprit).split()
    mainline = ["-m", "1"] if len(parents) > 2 else []
    _git("switch", "-c", branch)
    _git("revert", "--no-edit", *mainline, args.culprit)
    _git("push", "origin", branch)
    subject = _git("log", "-1", "--format=%s", args.culprit)
    pull = _api(
        f"/repos/{args.repo}/pulls",
        {
            "title": f"revert: {subject}",
            "head": branch,
            "base": "main",
            "body": (
                f"Main's full validation went red in {args.run_url}.\n\n"
                f"`{args.lane}` fails from {args.culprit} onwards and passes at every commit "
                "merged before it, so this reverts that commit. Merge it, or close it and "
                f"label the real fix `{FIX_LABEL}`."
            ),
        },
    )
    _api(f"/repos/{args.repo}/issues/{pull['number']}/labels", {"labels": [FIX_LABEL]})
    # A pull request opened with the workflow token starts no pull_request run.
    _api(f"/repos/{args.repo}/actions/workflows/{WORKFLOW}/dispatches", {"ref": branch})
    print(pull["html_url"])
    return 0


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    sub = parser.add_subparsers(dest="action", required=True)

    state_parser = sub.add_parser("state")
    state_parser.add_argument("--pr")
    state_parser.set_defaults(func=state)

    culprit_parser = sub.add_parser("culprit")
    culprit_parser.add_argument("--bad", required=True)
    culprit_parser.add_argument("--phases", nargs="+", required=True)
    culprit_parser.add_argument("--unit-command", required=True)
    culprit_parser.add_argument("--integration-command", required=True)
    culprit_parser.add_argument("--prepare-command", default="")
    culprit_parser.add_argument("--subdir", default=".")
    culprit_parser.set_defaults(func=culprit)

    revert_parser = sub.add_parser("revert")
    revert_parser.add_argument("--culprit", required=True)
    revert_parser.add_argument("--lane", required=True)
    revert_parser.add_argument("--run-url", required=True)
    revert_parser.set_defaults(func=revert)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
