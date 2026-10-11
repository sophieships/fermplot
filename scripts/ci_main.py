#!/usr/bin/env python3
"""Block merges while main's full validation is red.

``state`` tells a pull-request gate whether main is red and whether this pull request is
the labelled fix. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

WORKFLOW = "ci.yml"
FIX_LABEL = "fix-main"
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


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    sub = parser.add_subparsers(dest="action", required=True)

    state_parser = sub.add_parser("state")
    state_parser.add_argument("--pr")
    state_parser.set_defaults(func=state)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
