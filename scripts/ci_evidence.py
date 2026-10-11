#!/usr/bin/env python3
"""Find green CI evidence for a tested tree, so an identical tree is not validated twice.

``record`` writes the evidence a green run uploads as the ``ci-evidence-<tree>`` artifact,
``lookup`` decides whether a run may reuse it, and ``require-full`` refuses a tree without
green validation of every lane. Evidence that cannot be verified is never reused.
Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA = 1
WORKFLOW_PATH = ".github/workflows/ci.yml"
LANE_NAMES = ("backend", "frontend", "docstyle", "docs_models", "docs_build", "scientific")
BACKEND_JOBS = ("backend", "response-containment", "export-containment")
TEST_WINDOW = timedelta(days=7)
AUDIT_WINDOW = timedelta(hours=24)
UNVERIFIABLE = (urllib.error.URLError, OSError, ValueError, KeyError, zipfile.BadZipFile)


class Rejected(Exception):
    """Evidence exists but does not certify this request."""


class _DropAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    # Artifact downloads redirect to blob storage, which rejects a GitHub bearer token.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            redirected.remove_header("Authorization")
        return redirected


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO_ROOT, check=True, capture_output=True, text=True
    ).stdout.strip()


def _token() -> str:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        return token
    return subprocess.run(
        ["gh", "auth", "token"], check=True, capture_output=True, text=True
    ).stdout.strip()


def _get(path_or_url: str) -> bytes:
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    url = path_or_url if path_or_url.startswith("http") else f"{api}{path_or_url}"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {_token()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    opener = urllib.request.build_opener(_DropAuthOnRedirect)
    with opener.open(request, timeout=30) as response:
        return response.read()


def config_hash(runner: str) -> str:
    """Hash the inputs to a run that the tested tree does not contain."""
    payload = json.dumps({"schema": SCHEMA, "runner": runner}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _parse_lanes(pairs: list[str]) -> dict[str, bool]:
    given = dict(pair.split("=", 1) for pair in pairs)
    return {name: given.get(name, "true") == "true" for name in LANE_NAMES}


def _covers(evidence: dict, lanes: dict[str, bool]) -> bool:
    results = evidence["results"]
    ran = evidence["lanes"]
    # Science ran wherever backend or the focused job succeeded, whatever the lane flag says.
    if any(wanted and not ran[name] for name, wanted in lanes.items() if name != "scientific"):
        return False
    if lanes["backend"] and any(results[job] != "success" for job in BACKEND_JOBS):
        return False
    if lanes["frontend"] and results["frontend"] != "success":
        return False
    return not lanes["scientific"] or "success" in (results["backend"], results["scientific"])


def _age(evidence: dict) -> timedelta:
    return datetime.now(timezone.utc) - datetime.fromisoformat(evidence["created_at"])


def _verified(repo: str, artifact: dict) -> dict:
    with zipfile.ZipFile(io.BytesIO(_get(artifact["archive_download_url"]))) as archive:
        evidence = json.loads(archive.read("evidence.json"))
    run = json.loads(_get(f"/repos/{repo}/actions/runs/{evidence['run_id']}"))
    # A merge can start the next run seconds before the evidenced run is marked complete.
    for _ in range(3):
        if run["status"] == "completed":
            break
        time.sleep(10)
        run = json.loads(_get(f"/repos/{repo}/actions/runs/{evidence['run_id']}"))
    checks = {
        "schema": evidence["schema"] == SCHEMA,
        "uploading run": run["id"] == artifact["workflow_run"]["id"],
        "workflow": run["path"] == WORKFLOW_PATH,
        "repository": run["head_repository"]["full_name"] == repo,
        "conclusion": run["status"] == "completed" and run["conclusion"] == "success",
        "attempt": run["run_attempt"] == evidence["run_attempt"],
    }
    failed = [name for name, passed in checks.items() if not passed]
    if failed:
        raise Rejected(f"run {run['id']} fails: {', '.join(failed)}")
    evidence["url"] = run["html_url"]
    return evidence


def find(repo: str, tree: str, lanes: dict[str, bool], config: str | None) -> dict:
    """Return the newest verified evidence covering ``lanes``, or raise ``Rejected``."""
    listing = json.loads(
        _get(f"/repos/{repo}/actions/artifacts?name=ci-evidence-{tree}&per_page=20")
    )
    reasons = []
    artifacts = [item for item in listing["artifacts"] if not item["expired"]]
    for artifact in sorted(artifacts, key=lambda item: item["created_at"], reverse=True):
        try:
            evidence = _verified(repo, artifact)
        except Rejected as rejected:
            reasons.append(str(rejected))
            continue
        if evidence["tree"] != tree:
            reasons.append(f"run {evidence['run_id']} tested tree {evidence['tree']}")
        elif config is not None and evidence["config"] != config:
            reasons.append(f"run {evidence['run_id']} used config {evidence['config']}")
        elif not _covers(evidence, lanes):
            reasons.append(f"run {evidence['run_id']} did not run every lane needed")
        else:
            return evidence
    raise Rejected("; ".join(reasons) or f"no evidence for tree {tree}")


def record(args: argparse.Namespace) -> int:
    """Write the evidence file for the current green run."""
    needs = json.loads(args.needs_json)
    evidence = {
        "schema": SCHEMA,
        "tree": args.tree,
        "config": args.config,
        "run_id": int(os.environ["GITHUB_RUN_ID"]),
        "run_attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
        "event": os.environ["GITHUB_EVENT_NAME"],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "lanes": _parse_lanes(args.lane),
        "results": {job: value["result"] for job, value in needs.items()},
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(evidence, indent=2) + "\n")
    return 0


def lookup(args: argparse.Namespace) -> int:
    """Print the GitHub outputs that tell a run whether to reuse evidence."""
    tree = args.tree or _git("rev-parse", "HEAD^{tree}")
    config = config_hash(args.runner)
    outputs = {"tree": tree, "config": config, "reuse": "false", "audit": "run"}
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        print("ci_evidence: a dispatched run always validates.", file=sys.stderr)
    else:
        try:
            evidence = find(args.repo, tree, _parse_lanes(args.lane), config)
            if _age(evidence) > TEST_WINDOW:
                raise Rejected(f"run {evidence['run_id']} is older than {TEST_WINDOW.days} days")
            outputs["reuse"] = "true"
            outputs["evidence_url"] = evidence["url"]
            if _age(evidence) <= AUDIT_WINDOW:
                outputs["audit"] = "reuse"
        except Rejected as rejected:
            print(f"ci_evidence: validating, {rejected}", file=sys.stderr)
        except UNVERIFIABLE as error:
            print(f"ci_evidence: validating, evidence lookup failed: {error!r}", file=sys.stderr)
    print("\n".join(f"{key}={value}" for key, value in outputs.items()))
    return 0


def require_full(args: argparse.Namespace) -> int:
    """Exit non-zero unless HEAD's tree has green evidence for every lane."""
    tree = args.tree or _git("rev-parse", "HEAD^{tree}")
    try:
        evidence = find(args.repo, tree, dict.fromkeys(LANE_NAMES, True), None)
    except (Rejected, *UNVERIFIABLE, subprocess.CalledProcessError) as error:
        print(
            f"ci_evidence: no green full validation of tree {tree}: {error}\n"
            "  Dispatch one and retry once it is green: gh workflow run ci.yml --ref main",
            file=sys.stderr,
        )
        return 1
    print(f"ci_evidence: tree {tree} validated by {evidence['url']}", file=sys.stderr)
    if _age(evidence) > AUDIT_WINDOW and args.stale_audit_command:
        print("ci_evidence: that dependency audit is stale; auditing now.", file=sys.stderr)
        return subprocess.run(shlex.split(args.stale_audit_command), cwd=REPO_ROOT).returncode
    return 0


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    default_repo = os.environ.get("GITHUB_REPOSITORY")

    record_parser = sub.add_parser("record", help="write this green run's evidence file")
    record_parser.add_argument("--tree", required=True)
    record_parser.add_argument("--config", required=True)
    record_parser.add_argument("--needs-json", required=True)
    record_parser.add_argument("--lane", action="append", default=[], metavar="NAME=BOOL")
    record_parser.add_argument("--out", required=True)
    record_parser.set_defaults(func=record)

    lookup_parser = sub.add_parser("lookup", help="decide whether this run may reuse evidence")
    lookup_parser.add_argument("--repo", default=default_repo, required=default_repo is None)
    lookup_parser.add_argument("--runner", default="")
    lookup_parser.add_argument("--tree")
    lookup_parser.add_argument("--lane", action="append", default=[], metavar="NAME=BOOL")
    lookup_parser.set_defaults(func=lookup)

    full_parser = sub.add_parser("require-full", help="refuse a tree without full validation")
    full_parser.add_argument("--repo", default=default_repo, required=default_repo is None)
    full_parser.add_argument("--tree")
    full_parser.add_argument("--stale-audit-command")
    full_parser.set_defaults(func=require_full)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
