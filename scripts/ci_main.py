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
import xml.etree.ElementTree as ET
from collections.abc import Callable
from contextlib import contextmanager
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


def _decided_attempt(repo: str, run: dict, read: Callable[[str], dict]) -> dict | None:
    if run["status"] == "completed" and run["conclusion"] in DECIDED:
        return run
    attempt = run["run_attempt"]
    if not isinstance(attempt, int) or attempt < 1:
        raise ValueError("main run has no valid attempt number")
    # Rerunning a red snapshot must not hide its verdict behind an older green snapshot.
    for previous in range(attempt - 1, max(0, attempt - 11), -1):
        prior = read(f"/repos/{repo}/actions/runs/{run['id']}/attempts/{previous}")
        if (prior["run_attempt"] != previous
                or any(prior[key] != run[key] for key in (
                    "id", "head_sha", "head_branch", "event", "path"
                ))):
            raise ValueError("main rerun evidence does not identify the requested attempt")
        if prior["status"] == "completed" and prior["conclusion"] in DECIDED:
            return prior
    if attempt > 11:
        raise ValueError("main verdict is beyond the 10-attempt lookup bound")
    return None


def main_runs(
    repo: str, *, latest: bool = False, read: Callable[[str], dict] = _api
) -> list[dict]:
    """Return decided main runs, optionally resolving the latest verdict across reruns."""
    total = None
    for page in range(1, 11):
        query = "?branch=main&event=push&"
        query += f"per_page=100&page={page}" if latest else "status=completed&per_page=30"
        listing = read(f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs{query}")
        if not latest:
            # A run coalesced away is cancelled and says nothing about main.
            return [run for run in listing["workflow_runs"] if run["conclusion"] in DECIDED]
        count = listing["total_count"]
        batch = listing["workflow_runs"]
        if (not isinstance(count, int) or count < 0 or not isinstance(batch, list)
                or len(batch) != min(100, max(0, count - (page - 1) * 100))
                or (total is not None and count != total)):
            raise ValueError("main run history is incomplete or changed during pagination")
        total = count
        for run in batch:
            verdict = _decided_attempt(repo, run, read)
            if verdict is not None:
                return [verdict]
        if page * 100 >= total:
            return []
    raise ValueError("main verdict is beyond the 1000-run lookup bound")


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


class CannotRerun(Exception):
    """The available replay evidence cannot establish a safe revert."""


def _test_key(nodeid: str) -> tuple[str, str]:
    address, bracket, parameters = nodeid.partition("[")
    parts = address.split("::")
    parts[0] = parts[0].removesuffix(".py").replace("/", ".")
    return ".".join(parts[:-1]), parts[-1] + bracket + parameters


def outcomes(path: Path, ids: list[str], *, original: bool = False) -> dict:
    """Read complete pytest verdicts and exact failure identities from JUnit evidence."""
    keys = {_test_key(nodeid): nodeid for nodeid in ids}
    results = {}
    for case in ET.parse(path).iter("testcase"):
        key = (case.get("classname"), case.get("name"))
        errors = [child for child in case if child.tag in {"failure", "error"}]
        if key not in keys:
            if original and not errors:
                continue
            raise CannotRerun("JUnit contains an unaccounted test or collection failure")
        nodeid = keys[key]
        if nodeid in results or case.find("skipped") is not None:
            raise CannotRerun(f"incomplete or duplicate verdict for {nodeid}")
        results[nodeid] = [[error.tag, error.get("message", "")] for error in errors]
        if any(not message for _, message in results[nodeid]):
            raise CannotRerun(f"missing failure identity for {nodeid}")
    if set(results) != set(ids):
        raise CannotRerun("JUnit does not account for every selected test")
    return results


def failing_tests(args: argparse.Namespace) -> dict:
    """Pair failed phase IDs with the original JUnit identities and replay commands."""
    reports = {"ci-backend-unit": "unit.xml", "ci-integration": "integration.xml"}
    failed = {}
    for filename in args.phases:
        path = Path(filename)
        lane = path.name.removesuffix("-phases.ndjson")
        ids = sorted({
            row["nodeid"]
            for row in map(json.loads, path.read_text().splitlines())
            if row.get("outcome") == "failed" and "nodeid" in row
        })
        if not ids:
            continue
        if lane not in reports:
            raise CannotRerun(f"unsupported failing lane {lane}")
        expected = outcomes(path.with_name(reports[lane]), ids, original=True)
        if not all(expected.values()):
            raise CannotRerun(f"phase and JUnit failures disagree for {lane}")
        command = args.integration_command if lane == "ci-integration" else args.unit_command
        failed[lane] = {"ids": ids, "expected": expected, "command": shlex.split(command)}
    if not failed:
        raise CannotRerun("no supported failing test IDs")
    return failed


@contextmanager
def snapshot(commit: str):
    """Make an isolated checkout and remove it even when replay evidence is incomplete."""
    with tempfile.TemporaryDirectory(prefix="ci-culprit-") as scratch:
        tree = Path(scratch) / "tree"
        _git("worktree", "add", "--detach", str(tree), commit)
        try:
            yield tree
        finally:
            _git("worktree", "remove", "--force", str(tree))


def replay(tree: Path, proof: dict) -> dict:
    """Run every observed failing case once and require complete pytest reports."""
    print(f"ci_main: replaying {_git('-C', str(tree), 'rev-parse', '--short', 'HEAD')}",
          file=sys.stderr, flush=True)
    directory = tree / proof["subdir"]
    if proof["prepare"]:
        subprocess.run(proof["prepare"], cwd=directory, check=True, stdout=sys.stderr)
    results = {}
    for lane, evidence in proof["lanes"].items():
        report = tree.parent / f"{lane}.xml"
        report.unlink(missing_ok=True)
        command = [*evidence["command"], *evidence["ids"], f"--junitxml={report}"]
        code = subprocess.run(command, cwd=directory, stdout=sys.stderr).returncode
        if code not in {0, 1}:
            raise CannotRerun(f"{lane} exited {code}")
        results[lane] = outcomes(report, evidence["ids"])
        if (code == 1) != any(results[lane].values()):
            raise CannotRerun(f"{lane} exit status disagrees with its test report")
    return results


def _at(commit: str, proof: dict) -> dict:
    with snapshot(commit) as tree:
        return replay(tree, proof)


def _passing(results: dict) -> bool:
    return all(not failures for lane in results.values() for failures in lane.values())


def _remote_main() -> str:
    return _git("ls-remote", "--exit-code", "origin", "refs/heads/main").split()[0]


def culprit(args: argparse.Namespace) -> int:
    """Emit attribution only after the original failure and a current-main repair are proved."""
    proof_path = Path(args.proof)
    try:
        proof_path.unlink(missing_ok=True)
        ancestors = _git("rev-list", "--first-parent", args.bad).split()
        green = {run["head_sha"] for run in main_runs(args.repo)
                 if run["conclusion"] == "success"}
        good = next((sha for sha in ancestors[1:] if sha in green), None)
        if good is None:
            raise CannotRerun("no successful first-parent ancestor of the failed run")
        proof = {"bad": args.bad, "good": good, "lanes": failing_tests(args),
                 "prepare": shlex.split(args.prepare_command), "subdir": args.subdir}
        expected = {lane: evidence["expected"] for lane, evidence in proof["lanes"].items()}
        if _at(args.bad, proof) != expected:
            raise CannotRerun("the failed head does not reproduce the recorded failure")
        if not _passing(_at(good, proof)):
            raise CannotRerun("the successful baseline fails in the replay environment")
        candidate = None
        for commit in reversed(ancestors[:ancestors.index(good)]):
            result = expected if commit == args.bad else _at(commit, proof)
            if _passing(result):
                if candidate:
                    raise CannotRerun("the observed failure was repaired within the interval")
            elif result != expected:
                raise CannotRerun("failure identity changes within the interval")
            elif candidate is None:
                candidate = commit
        _git("fetch", "--quiet", "origin", "main")
        base = _git("rev-parse", "FETCH_HEAD")
        if args.bad not in _git("rev-list", "--first-parent", base).split():
            raise CannotRerun("the failed head is no longer on current main")
        if _at(base, proof) != expected:
            raise CannotRerun("current main does not reproduce the recorded failure")
        parents = _git("rev-list", "--parents", "-n", "1", candidate).split()
        with snapshot(base) as tree:
            mainline = ["-m", "1"] if len(parents) > 2 else []
            _git("-C", str(tree), "revert", "--no-edit", *mainline, candidate)
            if not _passing(replay(tree, proof)):
                raise CannotRerun("reverting the candidate does not repair current main")
            repaired = _git("-C", str(tree), "rev-parse", "HEAD")
        if _remote_main() != base:
            raise CannotRerun("main advanced during verification")
        proof.update(base=base, culprit=candidate, repaired=repaired)
        proof_path.write_text(json.dumps(proof))
        print(f"culprit={candidate}\nlane={','.join(proof['lanes'])}")
    except (
        CannotRerun, subprocess.CalledProcessError, OSError, ValueError, ET.ParseError, KeyError
    ) as error:
        print(f"ci_main: inconclusive: {error}", file=sys.stderr)
    return 0


def revert(args: argparse.Namespace) -> int:
    """Publish the proved repair only while it still repairs the current main snapshot."""
    try:
        proof = json.loads(Path(args.proof).read_text())
        if not proof["lanes"] or any(
            not evidence["expected"] or not all(evidence["expected"].values())
            for evidence in proof["lanes"].values()
        ):
            raise CannotRerun("the proof contains no observed failures")
        if _git("rev-list", "--parents", "-n", "1", proof["repaired"]).split() != [
            proof["repaired"], proof["base"]
        ]:
            raise CannotRerun("the proposed repair is not based on the proved main snapshot")
        if _remote_main() != proof["base"]:
            raise CannotRerun("main advanced after attribution")
        expected = {lane: evidence["expected"] for lane, evidence in proof["lanes"].items()}
        if _at(proof["base"], proof) != expected or not _passing(_at(proof["repaired"], proof)):
            raise CannotRerun("the proposed repair no longer reproduces and clears the failure")
        if _remote_main() != proof["base"]:
            raise CannotRerun("main advanced during repair verification")
    except (
        CannotRerun, subprocess.CalledProcessError, OSError, ValueError, ET.ParseError, KeyError
    ) as error:
        print(f"ci_main: inconclusive: {error}", file=sys.stderr)
        return 0
    branch = f"revert/{proof['culprit'][:12]}"
    _git("push", "origin", f"{proof['repaired']}:refs/heads/{branch}")
    subject = _git("log", "-1", "--format=%s", proof["culprit"])
    pull = _api(
        f"/repos/{args.repo}/pulls",
        {
            "title": f"revert: {subject}",
            "head": branch,
            "base": "main",
            "body": (
                f"Main's full validation went red in {args.run_url}.\n\n"
                f"The recorded failures in `{', '.join(proof['lanes'])}` reproduce at "
                f"{proof['bad']} and current main {proof['base']}, pass at the green baseline "
                f"{proof['good']}, and first appear at {proof['culprit']} with the same identity "
                "through the failed run. Reverting that commit on current main passes all "
                f"of those cases. The pull-request gate validates the resulting change. "
                f"Merge it, or close it and label the real fix `{FIX_LABEL}`."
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
    culprit_parser.add_argument("--proof", required=True)
    culprit_parser.add_argument("--unit-command", required=True)
    culprit_parser.add_argument("--integration-command", required=True)
    culprit_parser.add_argument("--prepare-command", default="")
    culprit_parser.add_argument("--subdir", default=".")
    culprit_parser.set_defaults(func=culprit)

    revert_parser = sub.add_parser("revert")
    revert_parser.add_argument("--proof", required=True)
    revert_parser.add_argument("--run-url", required=True)
    revert_parser.set_defaults(func=revert)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
